"""Run Terraform for one Redpanda cluster: its own working directory, its own state prefix."""
import asyncio
import json
import os
import shutil

STOCKOUT_MARKERS = ("ZONE_RESOURCE_POOL_EXHAUSTED", "GCE_STOCKOUT", "does not have enough resources")


class TerraformError(Exception):
    pass


class Stockout(TerraformError):
    """The zone could not supply the machines. Nothing was created."""


class TerraformRunner:
    def __init__(self, module_dir, work_root, bucket, binary="terraform"):
        self.module_dir, self.work_root, self.bucket, self.binary = module_dir, work_root, bucket, binary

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
        proc = await asyncio.create_subprocess_exec(
            self.binary, *args, cwd=work, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        errors, tail, captured = [], [], []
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
                errors.append(" ".join(x for x in (diag.get("summary", ""), diag.get("detail", "")) if x))
            emit(message)
            tail.append(message)
        rc = await proc.wait()
        if rc != 0:
            text = "\n".join(errors) if errors else "\n".join(tail[-10:]) or f"terraform {args[0]} exited {rc}"
            if any(marker in text for marker in STOCKOUT_MARKERS):
                raise Stockout(text)
            raise TerraformError(text)
        return "\n".join(captured)

    async def _init(self, work, cluster, emit):
        await self._run(work, ["init", "-input=false", "-no-color", f"-backend-config=bucket={self.bucket}",
                               f"-backend-config=prefix=clusters/{cluster}"], emit)

    async def apply(self, cluster, variables, emit):
        """Create or update the cluster's cloud resources. Returns the module's outputs."""
        work = self._prepare(cluster, variables)
        await self._init(work, cluster, emit)
        await self._run(work, ["apply", "-json", "-auto-approve", "-input=false"], emit)
        out = await self._run(work, ["output", "-json"], emit, capture=True)
        return {k: v.get("value") for k, v in json.loads(out or "{}").items()}

    async def destroy(self, cluster, variables, emit):
        """Remove the cluster's cloud resources. Safe when there are none."""
        work = self._prepare(cluster, variables)
        await self._init(work, cluster, emit)
        await self._run(work, ["destroy", "-json", "-auto-approve", "-input=false"], emit)

    async def forget(self, cluster):
        """Drop the local working directory. The (empty) state object stays in the bucket."""
        shutil.rmtree(self._workdir(cluster), ignore_errors=True)
