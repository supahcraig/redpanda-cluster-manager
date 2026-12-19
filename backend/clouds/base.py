"""What the control plane needs from a cloud. One subclass per cloud; nothing else names one."""
import re
from dataclasses import asdict, dataclass


class DefinitionError(ValueError):
    pass


@dataclass(frozen=True)
class Derived:
    vcpus: int
    cores: int       # Redpanda cores: 2 vCPUs are left for the kubelet and daemonsets, but never fewer than 1
    memory_gi: int   # Redpanda container memory
    raw_gb: int      # the local disks' total, as the cloud states it
    pvc_gi: int      # the striped volume less 2% for LVM metadata
    disks: int = 0   # local NVMe disks per broker, and the size of each
    disk_gb: int = 0
    arch: str = "x86_64"

    def as_dict(self):
        return asdict(self)


class Cloud:
    name = ""
    zone_re = re.compile(r"$^")
    stockout_markers = ()        # words in a Terraform error that mean "this zone has no capacity"
    reservation_address = ""     # the resource whose refusal is a stockout: nothing else exists yet
    # The Service annotations that make a load balancer private to the network. Without them it faces the internet.
    internal_lb_annotations = {}

    def derive(self, machine_type, disks, recorded=None):
        """What Redpanda is given on this machine. Raises DefinitionError if the cloud does not offer it.
        `recorded` is what record() returned when the definition was saved; with it, the cloud is not asked again."""
        raise NotImplementedError

    def record(self, machine_type):
        """What the machine type has, to keep with a definition, or None where that never needs looking up."""
        return None

    def fixed_disks(self, machine_type):
        """The disk count the machine type comes with, or None where the user chooses it."""
        return None

    def meta(self):
        """The machine choices, for GET /api/meta."""
        raise NotImplementedError

    def tf_variables(self, settings, definition, zones, nodeport):
        """The cluster module's variables. `zones` is the list of zones the brokers are spread over, evenly."""
        raise NotImplementedError

    def backend_config(self, bucket, cluster, region=""):
        """The -backend-config arguments that give a cluster its own state object."""
        raise NotImplementedError

    def import_ids(self, variables):
        """Where each of a cluster's resources lives in the cloud, by Terraform address, for `terraform import`."""
        raise NotImplementedError

    def held_description(self, name, zones):
        """In words, what a cluster may have in `zones`, by the names it is found under: for a failed release."""
        raise NotImplementedError

    def three_zones(self, settings, zones=None, machine_type=None):
        """Why a three-zone cluster cannot be made in `zones` (any three of the install's), with this machine type,
        or None if it can. With no zones: why no three-zone cluster can be made on this install at all."""
        listed = settings.zone_list
        if len(listed) < 3:
            return (f"this install has {len(listed)} zone{'' if len(listed) == 1 else 's'} ({', '.join(listed) or 'none'}); "
                    "a three-zone cluster needs an install with at least three")
        return None

    def zone_problems(self, settings):
        """The install's zones that no cluster can be placed in, each with the reason."""
        return {}

    def candidate_zones(self, settings, machine_type):
        """The zones "any zone" tries, in order."""
        return list(settings.zone_list)

    async def delete_node(self, settings, zone, node, emit, provider_id=None):
        """Delete one specific machine and shrink its group by one. `zone` is the zone of that machine."""
        raise NotImplementedError
