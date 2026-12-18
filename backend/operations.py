"""What an operation does, as steps. Every step can be run again safely."""
import asyncio
import time

import render
from engine import Engine, StepDef
from kube import RESOURCE_NAME
from schemas import ANY_ZONE
from clouds import get_cloud
from terraform_runner import Stockout


def tf_variables(ctx, zones, definition=None):
    """The cluster module's variables for brokers spread evenly over `zones`, a list."""
    return get_cloud().tf_variables(ctx.settings, definition or ctx.definition, list(zones), ctx.nodeport)


def secured_zones(ctx):
    """The zones the cluster's machines are in. One in this version: the zone recorded when it was secured."""
    return [ctx.zone] if ctx.zone else []


def _where(zones):
    return ", ".join(zones)


def candidate_zones(ctx):
    if ctx.zone:                              # already secured by an earlier attempt: never move
        return [ctx.zone]
    if ctx.definition.zones == [ANY_ZONE]:
        return get_cloud().candidate_zones(ctx.settings, ctx.definition.machine_type)
    return list(ctx.definition.zones)


async def reserve_and_create(ctx):
    """Terraform creates the reservation first; a zone without capacity fails there, in seconds, with nothing made."""
    d, refused = ctx.definition, []
    for zone in candidate_zones(ctx):
        ctx.emit(f"{zone}: asking for {d.brokers} x {d.machine_type} with {d.disks} local SSD(s) each")
        # Recorded before Terraform runs: if the run is cut off, or fails for any reason but a stockout,
        # something may exist in this zone, and a retry must come back to it and never move.
        await ctx.save_zone(zone)
        try:
            await ctx.terraform.apply(d.name, tf_variables(ctx, [zone]), ctx.emit)
        except Stockout as e:                 # the reservation was refused, so nothing exists in this zone
            await ctx.save_zone(None)
            ctx.emit(f"{zone}: no capacity ({e})")
            refused.append(f"{zone}: no capacity ({e})")
            continue
        ctx.emit(f"{zone}: capacity secured; the reservation bills from now")
        return
    if len(refused) == 1:
        raise RuntimeError(refused[0])
    raise RuntimeError("no zone in the region had capacity. " + "; ".join(refused))


async def _poll(ctx, timeout_s, check):
    """Call check(status, elapsed) until it returns True; it raises to fail. Returns the last status on timeout."""
    d, start = ctx.definition, time.monotonic()
    while True:
        status = await ctx.kube.status(render.namespace(d.name), d.name, d.brokers)
        elapsed = time.monotonic() - start
        if check(status, elapsed):
            return None
        if elapsed >= timeout_s:
            return status
        await asyncio.sleep(ctx.settings.poll_s)


async def wait_for_nodes(ctx):
    want, seen = ctx.definition.brokers, [None]

    def check(status, elapsed):
        if status.nodes_ready != seen[0]:
            seen[0] = status.nodes_ready
            ctx.emit(f"{status.nodes_ready} of {want} nodes ready")
        return status.nodes_ready >= want
    last = await _poll(ctx, ctx.settings.node_timeout_s, check)
    if last is not None:
        raise RuntimeError(f"{last.nodes_ready} of {want} nodes ready after {ctx.settings.node_timeout_s:.0f} s")


async def create_namespace(ctx):
    await ctx.kube.ensure_namespace(render.namespace(ctx.definition.name))


async def apply_resource(ctx):
    d = ctx.definition
    resource, ignored = render.redpanda_resource(d, d.derived(), ctx.nodeport)
    for path in ignored:
        ctx.emit(f"override ignored, the tool manages this field: {path}")
    await ctx.kube.apply_redpanda(render.namespace(d.name), resource)
    ctx.emit("Redpanda resource applied; the operator takes it from here")


async def wait_for_brokers(ctx):
    want, seen, grace = ctx.definition.brokers, [None], ctx.settings.pending_grace_s

    def check(status, elapsed):
        if status.brokers_ready != seen[0]:
            seen[0] = status.brokers_ready
            ctx.emit(f"{status.brokers_ready} of {want} brokers ready")
        if status.brokers_ready >= want:
            return True
        if status.pvcs_pending and elapsed >= grace:
            raise RuntimeError(
                f"{status.pvcs_pending} volume claim(s) still Pending after {grace:.0f} s. The storage driver "
                "could not make a volume on the node: check that the nodes' local SSDs match its device pattern.")
        return False
    last = await _poll(ctx, ctx.settings.broker_timeout_s, check)
    if last is not None:
        raise RuntimeError(f"{last.brokers_ready} of {want} brokers ready after {ctx.settings.broker_timeout_s:.0f} s")


async def ensure_console(kube, settings, name, nodeport):
    """Create or update a cluster's Console, and its public Service if the install allows any address in."""
    service = render.console_service(name, nodeport, settings.ui_address, settings.ui_allowed_cidr_list)
    await kube.apply_console(render.namespace(name), render.console_resource(name), service)
    return service


async def start_console(ctx):
    """The cluster is already up, so a Console that cannot start is reported here and does not fail the bring-up."""
    d = ctx.definition
    try:
        service = await ensure_console(ctx.kube, ctx.settings, d.name, ctx.nodeport)
    except Exception as e:
        ctx.emit(f"Console could not be started: {e}. The cluster itself is up; this step is tried again when "
                 "the control plane restarts.")
        return
    if service is None:
        ctx.emit("Console started inside the cluster. The install allows no outside address, so it is reached by port-forward.")
    else:
        ctx.emit(f"Console started; it will be on port {render.console_port(ctx.nodeport)} of the UI's address "
                 "once its load balancer is ready (a minute or two).")


async def delete_resource(ctx):
    ns = render.namespace(ctx.definition.name)
    await ctx.kube.delete_console(ns)
    await ctx.kube.delete_redpanda(ns)


async def delete_claims(ctx):
    """Delete the claims and give the storage driver time to remove the volumes while the nodes still exist."""
    ns = render.namespace(ctx.definition.name)
    await ctx.kube.delete_pvcs(ns)
    start = time.monotonic()
    while True:
        left = await ctx.kube.volumes_left(ns)
        if left == 0:
            return
        if time.monotonic() - start >= ctx.settings.volume_timeout_s:
            ctx.emit(f"{left} volumes still listed after {ctx.settings.volume_timeout_s:.0f} s; removing their "
                     "records. The data is on local SSDs and goes with the nodes.")
            await ctx.kube.delete_volumes(ns)
            return
        await asyncio.sleep(ctx.settings.poll_s)


async def destroy_nodes(ctx):
    # Terraform destroys whatever its state holds. With nothing built, any valid zone satisfies the module.
    zones = secured_zones(ctx) or candidate_zones(ctx)[:1]
    await ctx.terraform.destroy(ctx.definition.name, tf_variables(ctx, zones), ctx.emit)
    await ctx.save_zone(None)


async def delete_namespace(ctx):
    await ctx.kube.delete_namespace(render.namespace(ctx.definition.name))


async def forget_state(ctx):
    await ctx.terraform.forget(ctx.definition.name)


# --- changing the number of brokers of a running cluster ---
# The operation's "brokers" parameter is the count to end with. It is fixed when the operation starts, so a
# retry aims at the same count however far the first attempt got.

def _target(ctx):
    return int(ctx.params["brokers"])


async def grow_nodes(ctx):
    """Resize the reservations and the node pool in the cluster's own zones. A refusal changes nothing."""
    d, target, zones = ctx.definition, _target(ctx), secured_zones(ctx)
    if not zones:
        raise RuntimeError("no zone is recorded for this cluster, so its machines cannot be added to")
    where = _where(zones)
    grown = d.model_copy(update={"brokers": target})
    ctx.emit(f"{where}: asking for {target} x {d.machine_type} in all (now {d.brokers})")
    try:
        await ctx.terraform.apply(d.name, tf_variables(ctx, zones, grown), ctx.emit)
    except Stockout as e:
        raise RuntimeError(f"{where}: no capacity for more brokers ({e}). Nothing was changed; "
                           "the cluster carries on as it was.") from None
    await ctx.save_definition(grown)
    ctx.emit(f"{where}: capacity secured; the added machines bill from now")


async def _status(ctx):
    d = ctx.definition
    return await ctx.kube.status(render.namespace(d.name), d.name, d.brokers)


async def _admin(ctx, method, path):
    """Call Redpanda's admin API on a broker that is staying. Tries each until one answers."""
    ns, leaving, error = render.namespace(ctx.definition.name), ctx.params.get("pod"), None
    for b in (await _status(ctx)).brokers:
        if b.ready and b.pod_ip and b.pod != leaving:
            try:
                return await ctx.kube.admin(ns, b.pod_ip, method, path)
            except Exception as e:
                error = e
    raise RuntimeError(f"no broker answered the admin API ({method} {path}): {error or 'none is ready'}")


async def find_broker(ctx):
    """The broker that goes is always the highest-numbered pod: that is the one a StatefulSet removes."""
    if ctx.params.get("broker_id") is not None:
        return
    pod = f"{RESOURCE_NAME}-{_target(ctx)}"
    info = next((b for b in (await _status(ctx)).brokers if b.pod == pod), None)
    if info is None:
        raise RuntimeError(f"{pod} is not running, so there is no broker to remove")
    brokers = await _admin(ctx, "GET", "/v1/brokers")
    match = [b for b in brokers if str(b.get("internal_rpc_address", "")).split(".")[0] == pod]
    if not match:
        raise RuntimeError(f"Redpanda lists no broker at {pod}; its brokers are "
                           f"{', '.join(str(b.get('internal_rpc_address')) for b in brokers)}")
    await ctx.remember(pod=pod, broker_id=match[0]["node_id"], node=info.node, zone=info.zone)
    ctx.emit(f"{pod} is broker ID {match[0]['node_id']}, on machine {info.node}" + (f" in {info.zone}" if info.zone else ""))


async def _leave_cluster(ctx, recover):
    """Decommission the broker and wait until Redpanda no longer lists it.

    recover: the broker is already stopped, so partitions that lived only on it are recreated empty.
    """
    broker, ns = ctx.params["broker_id"], render.namespace(ctx.definition.name)
    stall, asked, recovered, best, left = ctx.settings.drain_stall_s, False, False, None, None
    progressed = time.monotonic()
    while True:
        brokers = await _admin(ctx, "GET", "/v1/brokers")
        me = next((b for b in brokers if b.get("node_id") == broker), None)
        if me is None:
            ctx.emit(f"broker {broker} has left the cluster")
            return
        if not asked and me.get("membership_status") != "draining":
            await _admin(ctx, "PUT", f"/v1/brokers/{broker}/decommission")
            ctx.emit(f"broker {broker}: decommission requested")
        asked = True
        if recover and not recovered:
            runner = next((b.pod for b in (await _status(ctx)).brokers if b.ready and b.pod != ctx.params["pod"]), None)
            if runner is None:
                raise RuntimeError("no broker is ready to run the recovery command")
            args = ["cluster", "partitions", "unsafe-recover", "--from-nodes", str(broker), "--no-confirm"]
            code, output = await ctx.kube.rpk(ns, runner, args, ctx.settings.rpk_timeout_s)
            ctx.emit(f"rpk {' '.join(args)} (exit {code})")
            for line in output.splitlines()[-20:]:
                ctx.emit(line)
            recovered = True
        try:
            left = (await _admin(ctx, "GET", f"/v1/brokers/{broker}/decommission")).get("replicas_left")
        except RuntimeError:
            left = left                       # it may have just finished; the next look at the broker list says
        if left is not None and (best is None or left < best):
            best, progressed = left, time.monotonic()
            ctx.emit(f"broker {broker}: {left} partition replicas left to move")
        if time.monotonic() - progressed >= stall:
            raise RuntimeError(_stalled(broker, left, stall, recover))
        await asyncio.sleep(ctx.settings.poll_s)


def _stalled(broker, left, stall, recover):
    head = f"no progress for {stall / 60:.0f} min with {left} partition replicas still on broker {broker}."
    if recover:
        return (f"{head} The broker is stopped and its remaining partitions could not be recreated or moved; "
                "a topic may need more brokers than are left. Retry keeps waiting.")
    return (f"{head} The other brokers may have no room, or a topic may need more brokers than would be left. "
            "The broker is still running and still draining: Retry keeps waiting. To give up its data, remove a "
            f"broker again with 'Remove without draining' ticked. To cancel the drain: rpk cluster brokers recommission {broker}")


async def drain_broker(ctx):
    if ctx.params.get("skip_drain"):
        ctx.emit("Skipped: this removal does not drain the broker first.")
        return
    await _leave_cluster(ctx, recover=False)


async def stop_broker(ctx):
    """Lower the broker count by one; the operator removes the highest-numbered pod."""
    d, target, pod = ctx.definition, _target(ctx), ctx.params["pod"]
    if d.brokers != target:
        await ctx.save_definition(d.model_copy(update={"brokers": target}))
    await apply_resource(ctx)
    seen = [None]

    def check(status, elapsed):
        there = any(b.pod == pod for b in status.brokers)
        now = (there, status.brokers_ready)
        if now != seen[0]:
            seen[0] = now
            ctx.emit(f"{pod} {'still there' if there else 'gone'}; {status.brokers_ready} of {target} brokers ready")
        return not there and status.brokers_ready >= target
    last = await _poll(ctx, ctx.settings.broker_timeout_s, check)
    if last is not None:
        raise RuntimeError(f"{pod} was not removed, or the other brokers were not all ready, "
                           f"after {ctx.settings.broker_timeout_s:.0f} s")


async def discard_data(ctx):
    if not ctx.params.get("skip_drain"):
        ctx.emit("Nothing to discard: the broker was drained before it was stopped.")
        return
    ctx.emit("The broker was stopped without draining. Partitions that lived only on it are recreated empty.")
    await _leave_cluster(ctx, recover=True)


async def delete_volume(ctx):
    """A StatefulSet keeps the claim of a pod it removes. Left behind, a later broker of the same number would
    wait for ever on a volume whose machine is gone."""
    ns, pod = render.namespace(ctx.definition.name), ctx.params["pod"]
    await ctx.kube.delete_claim(ns, pod)
    ctx.emit(f"volume claim of {pod} deleted")
    start = time.monotonic()
    while await ctx.kube.claim_volumes_left(ns, pod):
        if time.monotonic() - start >= ctx.settings.volume_timeout_s:
            ctx.emit("the volume is still listed; removing its record. The data is on local SSDs and goes with the machine.")
            await ctx.kube.delete_claim_volumes(ns, pod)
            return
        await asyncio.sleep(ctx.settings.poll_s)


async def delete_machine(ctx):
    """Delete the one machine the broker ran on. Shrinking the pool any other way lets GKE choose the machine."""
    d, node = ctx.definition, ctx.params.get("node")
    if not node:
        raise RuntimeError("the machine the broker ran on was not recorded, so no machine is deleted")
    if node not in await ctx.kube.nodes(d.name):
        ctx.emit(f"{node} is already gone")
        return
    if any(b.node == node for b in (await _status(ctx)).brokers):
        raise RuntimeError(f"{node} still runs a broker, so it is not deleted. Nothing was removed.")
    # The machine's own zone, read from its node's zone label when the broker was found; the cluster's zone if
    # the node had none.
    await ctx.cloud.delete_node(ctx.settings, ctx.params.get("zone") or ctx.zone, node, ctx.emit)
    start = time.monotonic()
    while node in await ctx.kube.nodes(d.name):
        if time.monotonic() - start >= ctx.settings.node_timeout_s:
            raise RuntimeError(f"{node} is still in the host cluster after {ctx.settings.node_timeout_s:.0f} s")
        await asyncio.sleep(ctx.settings.poll_s)
    ctx.emit(f"{node} deleted")


async def shrink_reservation(ctx):
    """Bring Terraform's node count and the reservation down to the brokers that are left."""
    d = ctx.definition
    machines = len(await ctx.kube.nodes(d.name))
    if machines > d.brokers:
        # Terraform would lower the pool's size and GKE would choose which machine goes: possibly a live broker's.
        raise RuntimeError(f"the node pool has {machines} machines for {d.brokers} brokers, so it is not resized. "
                           "The removed broker's machine must be deleted first.")
    await ctx.terraform.apply(d.name, tf_variables(ctx, secured_zones(ctx)), ctx.emit)
    ctx.emit("the reservation now covers only the brokers that are left")


def add_brokers(cluster):
    return [StepDef("Reserve capacity and add nodes", grow_nodes), StepDef("Wait for nodes", wait_for_nodes),
            StepDef("Apply Redpanda resource", apply_resource), StepDef("Wait for brokers", wait_for_brokers)]


def remove_broker(cluster):
    return [StepDef("Find the broker", find_broker), StepDef("Drain the broker", drain_broker),
            StepDef("Stop the broker", stop_broker), StepDef("Discard its data", discard_data),
            StepDef("Delete its volume", delete_volume), StepDef("Delete its machine", delete_machine),
            StepDef("Shrink the reservation", shrink_reservation)]


def bring_up(cluster):
    return [StepDef("Reserve capacity and create nodes", reserve_and_create), StepDef("Wait for nodes", wait_for_nodes),
            StepDef("Create namespace", create_namespace), StepDef("Apply Redpanda resource", apply_resource),
            StepDef("Wait for brokers", wait_for_brokers), StepDef("Start Console", start_console)]


def bring_down(cluster):
    return [StepDef("Delete Redpanda resource", delete_resource), StepDef("Delete volume claims", delete_claims),
            StepDef("Destroy nodes and reservation", destroy_nodes)]


def delete(cluster):
    return bring_down(cluster) + [StepDef("Delete namespace", delete_namespace),
                                  StepDef("Delete Terraform state", forget_state)]


def build_engine(kube, terraform, settings, flush_s=0.5, cloud=None):
    engine = Engine(kube, terraform, settings, flush_s=flush_s, cloud=cloud)
    # A change that fails leaves the cluster as it is, running; the failed operation is shown and can be retried.
    engine.register("add brokers", add_brokers, "changing", "running", failed_state="running")
    engine.register("remove broker", remove_broker, "changing", "running", failed_state="running")
    engine.register("bring up", bring_up, "building", "running")
    engine.register("bring down", bring_down, "stopping", "defined")
    engine.register("delete", delete, "deleting", None)
    return engine
