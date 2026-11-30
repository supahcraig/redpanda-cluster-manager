"""Kafka NodePorts. A NodePort is open on every node of the host cluster, so each Redpanda cluster needs its own."""
# Inside Kubernetes' default NodePort range. The chart's default admin NodePort (31644) is in this range;
# that is harmless because render.py keeps the external admin listener off.
FIRST, LAST = 31100, 31999


class NoPortsLeft(Exception):
    pass


def allocate(used):
    for port in range(FIRST, LAST + 1):
        if port not in used:
            return port
    raise NoPortsLeft(f"all {LAST - FIRST + 1} Kafka NodePorts are in use")
