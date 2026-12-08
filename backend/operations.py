"""What an operation does, as steps. Every step can be run again safely."""
import asyncio
import time

import render
from engine import Engine, StepDef
from schemas import ANY_ZONE
from terraform_runner import Stockout


def tf_variables(ctx, zone):
    s, d = ctx.settings, ctx.definition
    return {
        "project_id": s.project_id, "region": s.region, "zone": zone, "vpc_id": s.vpc_id,
        "host_cluster": s.host_cluster, "host_cluster_location": s.host_cluster_location,
        "node_service_account": s.node_service_account,
        "cluster_name": d.name, "machine_type": d.machine_type, "broker_count": d.brokers,
        "local_ssd_count": d.disks, "kafka_nodeport": ctx.nodeport, "client_cidrs": d.client_cidrs,
    }


def candidate_zones(ctx):
    if ctx.zone:                              # already secured by an earlier attempt: never move
        return [ctx.zone]
    if ctx.definition.zones == [ANY_ZONE]:
        return ctx.settings.zone_list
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
            await ctx.terraform.apply(d.name, tf_variables(ctx, zone), ctx.emit)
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
    zone = candidate_zones(ctx)[0]            # with nothing built, any valid zone satisfies the module
    await ctx.terraform.destroy(ctx.definition.name, tf_variables(ctx, zone), ctx.emit)
    await ctx.save_zone(None)


async def delete_namespace(ctx):
    await ctx.kube.delete_namespace(render.namespace(ctx.definition.name))


async def forget_state(ctx):
    await ctx.terraform.forget(ctx.definition.name)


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


def build_engine(kube, terraform, settings, flush_s=0.5):
    engine = Engine(kube, terraform, settings, flush_s=flush_s)
    engine.register("bring up", bring_up, "building", "running")
    engine.register("bring down", bring_down, "stopping", "defined")
    engine.register("delete", delete, "deleting", None)
    return engine
