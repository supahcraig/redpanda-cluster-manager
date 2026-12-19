"""What an operation does, as steps. Every step can be run again safely."""
import asyncio
import time

import render
from engine import Engine, StepDef
from kube import RESOURCE_NAME
from schemas import ANY_ZONE
from clouds import get_cloud
from terraform_runner import Stockout, TerraformError


def tf_variables(ctx, zones, definition=None):
    """The cluster module's variables for brokers spread evenly over `zones`, a list."""
    return get_cloud().tf_variables(ctx.settings, definition or ctx.definition, list(zones), ctx.nodeport)


def secured_zones(ctx):
    """The zones the cluster's machines are in, or may be in: recorded before Terraform first runs there."""
    return list(ctx.zones)


def _where(zones):
    return ", ".join(zones)


def _per_zone(d, zones):
    each = d.brokers // len(zones)
    return f"{each} x {d.machine_type}" + ("" if len(zones) == 1 else " in each zone") + \
        (f" with {d.disks} local SSD(s) each" if d.disks else "")


def attempts(ctx):
    """The zone lists bring-up tries, in order. Each is one zone, or a cluster's three zones together."""
    d = ctx.definition
    if ctx.zones:                             # an earlier attempt may have made something there: never move
        return [list(ctx.zones)]
    if d.zones == [ANY_ZONE]:
        return [[z] for z in get_cloud().candidate_zones(ctx.settings, d.machine_type)]
    return [list(d.zones)]


def _stopping(ctx):
    """The control plane is shutting down: what Terraform was doing is left as it is, for a retry to return to."""
    return getattr(ctx.terraform, "stopping", False)


async def release(ctx, zones):
    """Destroy whatever the cluster has in `zones` and confirm that nothing is left. Raises if anything may be.

    Remembered first, so that a retry finishes a release that did not."""
    d = ctx.definition
    await ctx.remember(releasing=list(zones))
    variables = tf_variables(ctx, zones)
    ctx.emit(f"{_where(zones)}: releasing everything this attempt made")
    try:
        await ctx.terraform.destroy(d.name, variables, ctx.emit)
        left = await ctx.terraform.leftovers(d.name, variables, ctx.emit)
    except Exception as e:
        raise ReleaseFailed(f"the release failed ({e}). {_may_exist(d, zones)}") from None
    if left:
        raise ReleaseFailed(f"after the release Terraform still holds {', '.join(left)}. {_may_exist(d, zones)}")
    await ctx.save_zones([])
    await ctx.remember(releasing=None)
    ctx.emit(f"{_where(zones)}: released; nothing of {d.name} is left there")


class ReleaseFailed(RuntimeError):
    pass


def _may_exist(d, zones):
    return (f"These may still exist and be billing: {get_cloud().held_description(d.name, zones)}. "
            "Retry finishes the release; Bring down also removes them.")


def _refused(e, zones):
    if isinstance(e, Stockout):
        named = e.zones or []
        if named:
            return f"no capacity in {_where(named)}"
        return f"no capacity in one or more of {_where(zones)} (Terraform did not say which)"
    return str(e)


async def reserve_and_create(ctx):
    """Terraform creates every reservation before any machine. One zone that refuses fails the apply within
    seconds, and then whatever the attempt made is released: a failed bring-up leaves nothing billing."""
    d = ctx.definition
    if ctx.params.get("releasing"):            # an earlier attempt's release did not finish
        await release(ctx, ctx.params["releasing"])
    refused = []
    for zones in attempts(ctx):
        where = _where(zones)
        ctx.emit(f"{where}: asking for {_per_zone(d, zones)}")
        # Recorded before Terraform runs: if the run is cut off, something may exist in these zones, and a
        # retry must come back to them and never move.
        await ctx.save_zones(zones)
        try:
            await ctx.terraform.apply(d.name, tf_variables(ctx, zones), ctx.emit)
        except Exception as e:
            if _stopping(ctx):
                raise
            if isinstance(e, Stockout) and len(zones) == 1:
                # The reservation was refused, so nothing exists in this zone. "Any zone" tries the next.
                await ctx.save_zones([])
                ctx.emit(f"{where}: no capacity ({e})")
                refused.append(f"{where}: no capacity ({e})")
                continue
            reason = _refused(e, zones)
            ctx.emit(f"{where}: {reason}")
            try:
                await release(ctx, zones)
            except ReleaseFailed as failed:
                raise RuntimeError(f"{where}: {reason}. {failed}") from None
            if len(zones) > 1:
                raise RuntimeError(f"{reason}. A three-zone cluster takes all three zones or none, so "
                                   f"{where} were all released; nothing is left or billing.") from None
            raise RuntimeError(f"{where}: {reason}. Everything the attempt made was released; nothing is left "
                               "or billing.") from None
        ctx.emit(f"{where}: capacity secured; the reservation{'s bill' if len(zones) > 1 else ' bills'} from now")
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
    # Terraform destroys whatever its state holds. With nothing recorded, any valid zone list satisfies the module.
    d = ctx.definition
    zones = secured_zones(ctx) or (list(d.zones) if d.zones != [ANY_ZONE] else attempts(ctx)[0])
    await ctx.terraform.destroy(d.name, tf_variables(ctx, zones), ctx.emit)
    await ctx.save_zones([])


async def delete_namespace(ctx):
    await ctx.kube.delete_namespace(render.namespace(ctx.definition.name))


async def forget_state(ctx):
    await ctx.terraform.forget(ctx.definition.name)


# --- changing the number of brokers of a running cluster ---
# The operation's "brokers" parameter is the count to end with. It is fixed when the operation starts, so a
# retry aims at the same count however far the first attempt got.

def _target(ctx):
    return int(ctx.params["brokers"])


async def put_back(ctx, zones):
    """Bring the reservations back to the cluster's own broker count after an add that failed on them."""
    d = ctx.definition
    await ctx.remember(restoring=True)
    try:
        await ctx.terraform.apply(d.name, tf_variables(ctx, zones), ctx.emit)
    except Exception as e:
        raise RuntimeError(f"putting the reservations back failed ({e}). The reservations in {_where(zones)} may be "
                           f"larger than the cluster's {d.brokers} brokers and bill for the difference. "
                           "Retry finishes putting them back, then asks again.") from None
    await ctx.remember(restoring=None)
    ctx.emit(f"{_where(zones)}: reservations put back to {d.brokers // len(zones)} each")


async def grow_nodes(ctx):
    """Resize the reservations and then the machines, in every one of the cluster's zones. A failure on the
    reservations changes nothing: those that grew are put back."""
    d, target, zones = ctx.definition, _target(ctx), secured_zones(ctx)
    if not zones:
        raise RuntimeError("no zone is recorded for this cluster, so its machines cannot be added to")
    if ctx.params.get("restoring"):            # an earlier attempt's put-back did not finish
        await put_back(ctx, zones)
    where = _where(zones)
    grown = d.model_copy(update={"brokers": target})
    ctx.emit(f"{where}: asking for {_per_zone(grown, zones)} (now {d.brokers} in all)")
    try:
        await ctx.terraform.apply(d.name, tf_variables(ctx, zones, grown), ctx.emit)
    except Exception as e:
        if _stopping(ctx):
            raise
        reason = _refused(e, zones)
        if isinstance(e, Stockout) and len(zones) == 1:     # the one reservation was refused: nothing changed
            raise RuntimeError(f"{where}: no capacity for more brokers ({e}). Nothing was changed; "
                               "the cluster carries on as it was.") from None
        if not (isinstance(e, Stockout) or (isinstance(e, TerraformError)
                                            and e.only_reservations(get_cloud().reservation_address))):
            # The machines may have been resized. Shrinking them back would let the cloud choose which
            # machine goes, possibly a running broker's, so the add is left for a retry to finish.
            raise RuntimeError(f"{where}: {e}. The machines may already have been changed, so nothing is put "
                               "back. Retry finishes the add.") from None
        ctx.emit(f"{where}: {reason}; putting back what grew")
        await put_back(ctx, zones)
        raise RuntimeError(f"{reason}. Every zone was put back to {d.brokers // len(zones)} broker(s); nothing was "
                           "changed and the cluster carries on as it was.") from None
    await ctx.save_definition(grown)
    ctx.emit(f"{where}: capacity secured; the added machines bill from now")


async def _status(ctx):
    d = ctx.definition
    return await ctx.kube.status(render.namespace(d.name), d.name, d.brokers)


def _leaving(ctx):
    return ctx.params.get("leaving") or []


async def _admin(ctx, method, path):
    """Call Redpanda's admin API on a broker that is staying. Tries each until one answers."""
    ns, error = render.namespace(ctx.definition.name), None
    going = {b["pod"] for b in _leaving(ctx)}
    for b in (await _status(ctx)).brokers:
        if b.ready and b.pod_ip and b.pod not in going:
            try:
                return await ctx.kube.admin(ns, b.pod_ip, method, path)
            except Exception as e:
                error = e
    raise RuntimeError(f"no broker answered the admin API ({method} {path}): {error or 'none is ready'}")


def leaving_pods(brokers, target):
    """The pods a StatefulSet removes going from `brokers` to `target`: always the highest-numbered."""
    return [f"{RESOURCE_NAME}-{i}" for i in range(target, brokers)]


def uneven_removal(status, pods):
    """Why removing `pods` from a three-zone cluster would leave it uneven, or None. They must be one per zone."""
    zones = {b.pod: b.zone for b in status.brokers}
    found = [zones.get(p) for p in pods]
    if None in found or len(set(found)) != len(pods):
        where = ", ".join(f"{p} in {zones.get(p) or 'no known zone'}" for p in pods)
        return (f"the brokers that would go ({where}) are not one in each zone, so removing them would leave the "
                "cluster uneven. Nothing was changed.")
    return None


async def find_broker(ctx):
    """The brokers that go are always the highest-numbered pods: those are the ones a StatefulSet removes.
    One from a one-zone cluster; three, one per zone, from a three-zone cluster."""
    if _leaving(ctx):
        return
    d, target = ctx.definition, _target(ctx)
    pods, status = leaving_pods(d.brokers, target), await _status(ctx)
    if len(pods) > 1:
        uneven = uneven_removal(status, pods)
        if uneven:
            raise RuntimeError(uneven)
    brokers, leaving = await _admin(ctx, "GET", "/v1/brokers"), []
    for pod in pods:
        info = next((b for b in status.brokers if b.pod == pod), None)
        if info is None:
            raise RuntimeError(f"{pod} is not running, so there is no broker to remove")
        match = [b for b in brokers if str(b.get("internal_rpc_address", "")).split(".")[0] == pod]
        if not match:
            raise RuntimeError(f"Redpanda lists no broker at {pod}; its brokers are "
                               f"{', '.join(str(b.get('internal_rpc_address')) for b in brokers)}")
        leaving.append({"pod": pod, "broker_id": match[0]["node_id"], "node": info.node, "zone": info.zone})
    await ctx.remember(leaving=leaving)
    for b in leaving:
        ctx.emit(f"{b['pod']} is broker ID {b['broker_id']}, on machine {b['node']}" + (f" in {b['zone']}" if b["zone"] else ""))


async def _leave_cluster(ctx, recover):
    """Decommission the brokers and wait until Redpanda no longer lists any of them.

    recover: the brokers are already stopped, so partitions that lived only on them are recreated empty.
    """
    ids, ns = [b["broker_id"] for b in _leaving(ctx)], render.namespace(ctx.definition.name)
    going = {b["pod"] for b in _leaving(ctx)}
    stall, asked, recovered, best, left = ctx.settings.drain_stall_s, set(), False, None, {}
    progressed = time.monotonic()
    while True:
        brokers = await _admin(ctx, "GET", "/v1/brokers")
        here = {b.get("node_id"): b for b in brokers if b.get("node_id") in ids}
        for broker in ids:
            if broker not in here and broker not in asked:
                asked.add(broker)                # already gone
        if not here:
            ctx.emit(f"broker{'s' if len(ids) > 1 else ''} {', '.join(map(str, ids))} "
                     f"{'have' if len(ids) > 1 else 'has'} left the cluster")
            return
        for broker, me in here.items():
            if broker not in asked and me.get("membership_status") != "draining":
                await _admin(ctx, "PUT", f"/v1/brokers/{broker}/decommission")
                ctx.emit(f"broker {broker}: decommission requested")
            asked.add(broker)
        if recover and not recovered:
            runner = next((b.pod for b in (await _status(ctx)).brokers if b.ready and b.pod not in going), None)
            if runner is None:
                raise RuntimeError("no broker is ready to run the recovery command")
            args = ["cluster", "partitions", "unsafe-recover", "--from-nodes", ",".join(map(str, ids)), "--no-confirm"]
            code, output = await ctx.kube.rpk(ns, runner, args, ctx.settings.rpk_timeout_s)
            ctx.emit(f"rpk {' '.join(args)} (exit {code})")
            for line in output.splitlines()[-20:]:
                ctx.emit(line)
            recovered = True
        for broker in here:
            try:
                left[broker] = (await _admin(ctx, "GET", f"/v1/brokers/{broker}/decommission")).get("replicas_left")
            except RuntimeError:
                pass                             # it may have just finished; the next look at the broker list says
        total = sum(v for b, v in left.items() if b in here and v is not None) if left else None
        if total is not None and (best is None or total < best):
            best, progressed = total, time.monotonic()
            ctx.emit(f"broker{'s' if len(here) > 1 else ''} {', '.join(map(str, here))}: {total} partition replicas left to move")
        if time.monotonic() - progressed >= stall:
            raise RuntimeError(_stalled(list(here), total, stall, recover))
        await asyncio.sleep(ctx.settings.poll_s)


def _stalled(brokers, left, stall, recover):
    names = ", ".join(map(str, brokers))
    head = f"no progress for {stall / 60:.0f} min with {left} partition replicas still on broker {names}."
    if recover:
        return (f"{head} The broker is stopped and its remaining partitions could not be recreated or moved; "
                "a topic may need more brokers than are left. Retry keeps waiting.")
    undo = "; ".join(f"rpk cluster brokers recommission {b}" for b in brokers)
    return (f"{head} The other brokers may have no room, or a topic may need more brokers than would be left. "
            "The broker is still running and still draining: Retry keeps waiting. To give up its data, remove a "
            f"broker again with 'Remove without draining' ticked. To cancel the drain: {undo}")


async def drain_broker(ctx):
    if ctx.params.get("skip_drain"):
        ctx.emit("Skipped: this removal does not drain the broker first.")
        return
    await _leave_cluster(ctx, recover=False)


async def stop_broker(ctx):
    """Lower the broker count; the operator removes the highest-numbered pods."""
    d, target = ctx.definition, _target(ctx)
    pods = [b["pod"] for b in _leaving(ctx)]
    if d.brokers != target:
        await ctx.save_definition(d.model_copy(update={"brokers": target}))
    await apply_resource(ctx)
    seen = [None]

    def check(status, elapsed):
        there = [b.pod for b in status.brokers if b.pod in pods]
        now = (tuple(there), status.brokers_ready)
        if now != seen[0]:
            seen[0] = now
            ctx.emit(f"{', '.join(there) + ' still there' if there else ', '.join(pods) + ' gone'}; "
                     f"{status.brokers_ready} of {target} brokers ready")
        return not there and status.brokers_ready >= target
    last = await _poll(ctx, ctx.settings.broker_timeout_s, check)
    if last is not None:
        raise RuntimeError(f"{', '.join(pods)} {'were' if len(pods) > 1 else 'was'} not removed, or the other "
                           f"brokers were not all ready, after {ctx.settings.broker_timeout_s:.0f} s")


async def discard_data(ctx):
    if not ctx.params.get("skip_drain"):
        ctx.emit("Nothing to discard: the broker was drained before it was stopped.")
        return
    ctx.emit("The broker was stopped without draining. Partitions that lived only on it are recreated empty.")
    await _leave_cluster(ctx, recover=True)


async def delete_volume(ctx):
    """A StatefulSet keeps the claim of a pod it removes. Left behind, a later broker of the same number would
    wait for ever on a volume whose machine is gone."""
    ns = render.namespace(ctx.definition.name)
    for pod in [b["pod"] for b in _leaving(ctx)]:
        await ctx.kube.delete_claim(ns, pod)
        ctx.emit(f"volume claim of {pod} deleted")
        start = time.monotonic()
        while await ctx.kube.claim_volumes_left(ns, pod):
            if time.monotonic() - start >= ctx.settings.volume_timeout_s:
                ctx.emit("the volume is still listed; removing its record. The data is on local SSDs and goes with the machine.")
                await ctx.kube.delete_claim_volumes(ns, pod)
                break
            await asyncio.sleep(ctx.settings.poll_s)


async def delete_machine(ctx):
    """Delete the machines the brokers ran on, each in its own zone. Shrinking the pool any other way lets the
    cloud choose the machine."""
    d, leaving = ctx.definition, _leaving(ctx)
    for b in leaving:
        if not b.get("node"):
            raise RuntimeError(f"the machine {b['pod']} ran on was not recorded, so no machine is deleted")
    brokers_on = {x.node for x in (await _status(ctx)).brokers}
    for b in leaving:
        node = b["node"]
        if node not in await ctx.kube.nodes(d.name):
            ctx.emit(f"{node} is already gone")
            continue
        if node in brokers_on:
            raise RuntimeError(f"{node} still runs a broker, so it is not deleted. Nothing was removed.")
        # The machine's own zone, read from its node's zone label when the broker was found; the cluster's one
        # zone if the node had none. With three zones and no label, guessing could delete in the wrong zone.
        zone = b.get("zone") or (ctx.zones[0] if len(ctx.zones) == 1 else None)
        if zone is None:
            raise RuntimeError(f"the zone of {node} was not recorded, so it is not deleted")
        await ctx.cloud.delete_node(ctx.settings, zone, node, ctx.emit)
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
    ctx.emit(f"the reservation{'s' if len(ctx.zones) > 1 else ''} now cover{'' if len(ctx.zones) > 1 else 's'} only the brokers that are left")


# --- failing a broker on purpose, for failure testing ---
# The broker's machine is cordoned and its pod deleted. The StatefulSet makes the pod again, but its volume is
# on that machine's local disks, so it waits, Pending, until the machine is uncordoned. Nothing is released: the
# machine and its reservation stay, so the cluster's shape and its even spread are unchanged.

async def hold_machine(ctx):
    d, pod = ctx.definition, ctx.params["pod"]
    if not ctx.params.get("node"):
        info = next((b for b in (await _status(ctx)).brokers if b.pod == pod), None)
        if info is None or not info.node:
            raise RuntimeError(f"{pod} is not on a machine, so there is nothing to fail")
        await ctx.remember(node=info.node, zone=info.zone)
    await ctx.kube.cordon(d.name, ctx.params["node"], True)
    ctx.emit(f"{ctx.params['node']} cordoned: nothing new is scheduled on it")


async def stop_held_broker(ctx):
    d, pod, node = ctx.definition, ctx.params["pod"], ctx.params["node"]
    await ctx.kube.delete_pod(render.namespace(d.name), pod)
    ctx.emit(f"{pod} deleted; it is made again but cannot start until {node} is uncordoned")
    seen = [None]

    def check(status, elapsed):
        b = next((x for x in status.brokers if x.pod == pod), None)
        down = b is None or not b.ready
        if down != seen[0]:
            seen[0] = down
            ctx.emit(f"{pod} {'is down' if down else 'still running'}; {status.brokers_ready} brokers ready")
        return down
    last = await _poll(ctx, ctx.settings.broker_timeout_s, check)
    if last is not None:
        raise RuntimeError(f"{pod} was still running after {ctx.settings.broker_timeout_s:.0f} s")


async def release_held(ctx):
    d = ctx.definition
    held = (await _status(ctx)).held_down
    if not held:
        ctx.emit("no machine of this cluster is held down")
    for node in held:
        await ctx.kube.cordon(d.name, node, False)
        ctx.emit(f"{node} uncordoned; its broker can start again")


def fail_broker(cluster):
    return [StepDef("Hold its machine", hold_machine), StepDef("Stop the broker", stop_held_broker)]


def restore_brokers(cluster):
    return [StepDef("Release held machines", release_held), StepDef("Wait for brokers", wait_for_brokers)]


def add_brokers(cluster):
    return [StepDef("Reserve capacity and add nodes", grow_nodes), StepDef("Wait for nodes", wait_for_nodes),
            StepDef("Apply Redpanda resource", apply_resource), StepDef("Wait for brokers", wait_for_brokers)]


def zones_spread(definition):
    """How many zones a cluster's brokers are spread over, from its definition (a dict): 1, or 3."""
    zones = definition.get("zones") or []
    return len(zones) if len(zones) > 1 else 1


def remove_broker(cluster):
    if zones_spread(cluster.definition) > 1:
        return [StepDef("Find the brokers", find_broker), StepDef("Drain the brokers", drain_broker),
                StepDef("Stop the brokers", stop_broker), StepDef("Discard their data", discard_data),
                StepDef("Delete their volumes", delete_volume), StepDef("Delete their machines", delete_machine),
                StepDef("Shrink the reservations", shrink_reservation)]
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
    engine.register("fail broker", fail_broker, "changing", "running", failed_state="running")
    engine.register("restore brokers", restore_brokers, "changing", "running", failed_state="running")
    engine.register("bring up", bring_up, "building", "running")
    engine.register("bring down", bring_down, "stopping", "defined")
    engine.register("delete", delete, "deleting", None)
    return engine
