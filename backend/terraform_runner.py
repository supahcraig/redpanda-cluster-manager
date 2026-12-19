"""Run Terraform for one Redpanda cluster: its own working directory, its own state prefix.

The engine allows one operation per cluster and the chart runs one pod, so when a run
starts, nothing else can legitimately hold that cluster's state lock or be half-way
through creating its resources. Two leftovers of a run that was cut off are therefore
repaired here: a stale lock is released, and a resource that exists but is missing from
the state is adopted. Both only ever concern names this tool owns (cm-<cluster>...).
"""
import asyncio
import json
import os
import re
import shutil
import signal

LOCK_TIMEOUT = "-lock-timeout=30s"


class TerraformError(Exception):
    """addresses: the resources Terraform reported an error on, where it said (None where it did not)."""

    def __init__(self, text, addresses=()):
        super().__init__(text)
        self.addresses = list(addresses)

    def only_reservations(self, reservation_address):
        """True if every error was on a reservation, so no machine was touched: they all wait for the reservations."""
        return bool(self.addresses) and all(a and a.startswith(reservation_address) for a in self.addresses)


ZONE_KEY = re.compile(r'\["([^"]+)"\]$')


class Stockout(TerraformError):
    """A zone refused a reservation. Nothing but reservations was created.

    zones: the zones that refused, read from the errors' addresses; empty if Terraform did not say.
    """

    def __init__(self, text, addresses=(), zones=()):
        super().__init__(text, addresses)
        self.zones = list(zones)


class _Locked(TerraformError):
    def __init__(self, text, lock_id):
        super().__init__(text)
        self.lock_id = lock_id


class TerraformRunner:
    def __init__(self, module_dir, work_root, bucket, binary="terraform", cloud=None, region=""):
        self.module_dir, self.work_root, self.bucket, self.binary = module_dir, work_root, bucket, binary
        self.region = region
        if cloud is None:
            from clouds import get_cloud
            cloud = get_cloud()
        self.cloud = cloud
        self._procs = set()
        self._stopping = False

    @property
    def stopping(self):
        """True once shutdown has begun: a run that fails now was cut off, not refused."""
        return self._stopping

    def _workdir(self, cluster):
        return os.path.join(self.work_root, cluster)

    def _prepare(self, cluster, variables):
        work = self._workdir(cluster)
        os.makedirs(work, exist_ok=True)
        for name in os.listdir(self.module_dir):
            if name.endswith(".tf"):
                shutil.copy(os.path.join(self.module_dir, name), os.path.join(work, name))
        with open(os.path.join(work, "cluster.auto.tfvars.json"), "w") as f:
            json.dump(variables, f, indent=2)
        return work

    async def _run(self, work, args, emit, capture=False):
        if self._stopping:
            raise TerraformError("the control plane is shutting down")
        proc = await asyncio.create_subprocess_exec(
            self.binary, *args, cwd=work, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        self._procs.add(proc)
        errors, tail, captured = [], [], []     # errors: (text, resource address or None)
        try:
            async for raw in proc.stdout:
                line = raw.decode(errors="replace").rstrip("\n")
                if capture:
                    captured.append(line)
                    continue
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                    if not isinstance(ev, dict):
                        raise ValueError
                except ValueError:
                    emit(line)
                    tail.append(line)
                    continue
                message = ev.get("@message", line)
                diag = ev.get("diagnostic") or {}
                if diag.get("severity") == "error":
                    text = " ".join(x for x in (diag.get("summary", ""), diag.get("detail", "")) if x)
                    errors.append((text, diag.get("address")))
                emit(message)
                tail.append(message)
            rc = await proc.wait()
        finally:
            self._procs.discard(proc)
        if rc != 0:
            text = "\n".join(t for t, _ in errors) if errors else "\n".join(tail[-10:]) or f"terraform {args[0]} exited {rc}"
            if "Error acquiring the state lock" in text:
                found = re.search(r"\bID:\s+(\S+)", text)
                raise _Locked(text, found.group(1) if found else None)
            # A stockout is the reservation being refused. The same words on any other resource are not one:
            # by then the reservation exists, and the zone must not be given up.
            markers = self.cloud.stockout_markers
            refused = [t for t, address in errors if any(m in t for m in markers)
                       and (address is None or address.startswith(self.cloud.reservation_address))]
            addresses = [address for _, address in errors]
            if refused or (not errors and any(m in text for m in markers)):
                zones = []
                for t, address in errors:
                    found = ZONE_KEY.search(address or "")
                    if found and any(m in t for m in markers) and found.group(1) not in zones:
                        zones.append(found.group(1))
                raise Stockout(text, addresses, zones)
            raise TerraformError(text, addresses)
        return "\n".join(captured)

    async def _run_unlocking(self, work, args, emit):
        """Run; if a lock left by a run that was cut off is in the way, release it and run once more."""
        try:
            return await self._run(work, args, emit)
        except _Locked as e:
            if e.lock_id is None:
                raise TerraformError(str(e)) from None
            emit(f"releasing a stale state lock ({e.lock_id}) left by a run that was cut off")
            try:
                await self._run(work, ["force-unlock", "-force", e.lock_id], emit)
                return await self._run(work, args, emit)
            except _Locked as again:
                raise TerraformError(str(again)) from None

    async def _init(self, work, cluster, emit):
        await self._run(work, ["init", "-input=false", "-no-color",
                               *self.cloud.backend_config(self.bucket, cluster, self.region)], emit)

    async def _adopt(self, work, variables, emit):
        """Bring into the state any of the cluster's resources that exist in the cloud but are missing from it."""
        try:
            in_state = set((await self._run(work, ["state", "list"], emit, capture=True)).split())
        except TerraformError:
            in_state = set()
        for address, resource_id in (await asyncio.to_thread(self.cloud.import_ids, variables)).items():   # AWS looks them up
            if address in in_state:
                continue
            emit(f"adopting {address} if it exists ({resource_id})")
            try:
                await self._run(work, ["import", "-input=false", "-no-color", address, resource_id], emit)
            except TerraformError:
                emit(f"{address} is not there to adopt")

    async def apply(self, cluster, variables, emit):
        """Create or update the cluster's cloud resources. Returns the module's outputs."""
        work = self._prepare(cluster, variables)
        await self._init(work, cluster, emit)
        args = ["apply", "-json", "-auto-approve", "-input=false", LOCK_TIMEOUT]
        try:
            await self._run_unlocking(work, args, emit)
        except Stockout:
            raise
        except TerraformError as e:
            if "already exists" not in str(e).lower():
                raise
            emit("a resource of this cluster already exists but is not in the state: a run was cut off while creating it")
            await self._adopt(work, variables, emit)
            await self._run_unlocking(work, args, emit)
        out = await self._run(work, ["output", "-json"], emit, capture=True)
        try:
            return {k: v.get("value") for k, v in json.loads(out or "{}").items()}
        except (ValueError, AttributeError):
            raise TerraformError(f"could not read Terraform's outputs: {out[-300:]}") from None

    async def destroy(self, cluster, variables, emit):
        """Remove the cluster's cloud resources. Safe when there are none."""
        work = self._prepare(cluster, variables)
        await self._init(work, cluster, emit)
        await self._adopt(work, variables, emit)      # so nothing a cut-off run made is left behind
        await self._run_unlocking(work, ["destroy", "-json", "-auto-approve", "-input=false", LOCK_TIMEOUT], emit)

    async def leftovers(self, cluster, variables, emit):
        """What of the cluster's still exists: its state, after anything found in the cloud under its names is
        adopted into it. Data sources and the module's own checks are not cloud resources and are left out."""
        work = self._prepare(cluster, variables)
        await self._init(work, cluster, emit)
        await self._adopt(work, variables, emit)
        listed = (await self._run(work, ["state", "list"], emit, capture=True)).split()
        return [a for a in listed if not a.startswith(("data.", "terraform_data."))]

    async def forget(self, cluster):
        """Drop the local working directory. The (empty) state object stays in the bucket."""
        shutil.rmtree(self._workdir(cluster), ignore_errors=True)

    async def shutdown(self, grace_s):
        """Interrupt running Terraform and wait: it finishes the resource in hand, saves state and unlocks."""
        self._stopping = True
        procs = list(self._procs)
        for proc in procs:
            try:
                proc.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass
        if procs:
            await asyncio.wait([asyncio.ensure_future(p.wait()) for p in procs], timeout=grace_s)
