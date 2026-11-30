"""Kafka NodePorts. A NodePort is open on every node of the host cluster, so each Redpanda cluster needs its own."""
FIRST, LAST = 31100, 31999   # inside Kubernetes' default NodePort range, clear of the chart's own defaults


class NoPortsLeft(Exception):
    pass


def allocate(used):
    for port in range(FIRST, LAST + 1):
        if port not in used:
            return port
    raise NoPortsLeft(f"all {LAST - FIRST + 1} Kafka NodePorts are in use")
