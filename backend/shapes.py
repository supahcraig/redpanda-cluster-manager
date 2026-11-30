"""Broker machine shapes: what GCP offers and what Redpanda is given on each."""
import math
import re
from dataclasses import asdict, dataclass

GB_PER_DISK = 375  # GCP sizes each local SSD at 375 GB
MACHINE_RE = re.compile(r"^n2d-standard-(\d+)$")

# Allowed local SSD counts per N2D machine size.
# Source: https://docs.cloud.google.com/compute/docs/disks/local-ssd
# ("Choose a valid number of Local SSD disks", N2D rows), read 2026-11-23.
# terraform/cluster/variables.tf carries the same table; change both together.
ALLOWED_DISKS = {
    (2, 4, 8, 16): (1, 2, 4, 8, 16, 24),
    (32, 48): (2, 4, 8, 16, 24),
    (64, 80): (4, 8, 16, 24),
    (96, 128, 224): (8, 16, 24),
}


class DefinitionError(ValueError):
    pass


@dataclass(frozen=True)
class Derived:
    vcpus: int
    cores: int       # Redpanda cores: 2 vCPUs are left for the kubelet and daemonsets, but never fewer than 1
    memory_gi: int   # Redpanda container memory: 3 Gi per vCPU
    raw_gb: int
    pvc_gi: int      # the striped volume less 2% for LVM metadata

    def as_dict(self):
        return asdict(self)


def allowed_disks(vcpus):
    for sizes, counts in ALLOWED_DISKS.items():
        if vcpus in sizes:
            return counts
    return None


def machine_sizes():
    return sorted(size for sizes in ALLOWED_DISKS for size in sizes)


def derive(machine_type, disks):
    match = MACHINE_RE.match(machine_type)
    if not match:
        raise DefinitionError(f"machine type must be n2d-standard-<N>, got {machine_type}")
    vcpus = int(match.group(1))
    counts = allowed_disks(vcpus)
    if counts is None:
        sizes = ", ".join(map(str, machine_sizes()))
        raise DefinitionError(f"{machine_type} is not an N2D standard size; sizes are {sizes} vCPUs")
    if disks not in counts:
        raise DefinitionError(
            f"{machine_type} does not offer {disks} local SSD disks; "
            f"allowed counts are {', '.join(map(str, counts))}"
        )
    raw = disks * GB_PER_DISK
    return Derived(vcpus=vcpus, cores=max(1, vcpus - 2), memory_gi=3 * vcpus, raw_gb=raw, pvc_gi=math.floor(raw * 0.98))
