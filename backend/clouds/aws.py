"""AWS: any EC2 family with local NVMe disks. What a machine type has is read from the EC2 API, never kept here."""
import asyncio
import json
import math
import os
import re
import time
from dataclasses import asdict, dataclass

from clouds.base import Cloud, DefinitionError, Derived

TYPE_RE = re.compile(r"^([a-z][a-z0-9-]*)\.([a-z0-9-]+)$")
FAMILY_RE = re.compile(r"^[a-z][a-z0-9-]*$")
FAILURE_TTL_S = 30       # a read of EC2 that failed is not tried again for this long: requests must not queue up behind it
MEMORY_SHARE = 0.75      # of the machine's memory, given to Redpanda; the rest is the kubelet's, the OS's and daemonsets'
VOLUME_SHARE = 0.98      # of the disks, less LVM metadata, as on GCP


class CatalogueError(RuntimeError):
    """The EC2 API could not be read."""


@dataclass(frozen=True)
class InstanceType:
    name: str
    family: str
    vcpus: int
    memory_mib: int
    arch: str          # x86_64 or arm64
    disks: int         # instance-store disks; 0 if the type has none
    disk_gb: int       # each, in GB (10^9 bytes), as EC2 states it
    nvme: bool
    metal: bool

    @property
    def usable(self):
        return self.nvme and self.disks >= 1 and not self.metal


def family_of(machine_type):
    match = TYPE_RE.match(machine_type)
    if not match:
        raise DefinitionError(f"machine type must be family.size, such as i4i.4xlarge; got {machine_type}")
    return match.group(1)


class Ec2:
    """The EC2 API, as the control plane's own role."""

    def __init__(self, region, client=None, autoscaling=None):
        self.region, self._client, self._autoscaling = region, client, autoscaling

    def _config(self):
        from botocore.config import Config
        # These calls are made while a request or an operation waits, so an API that does not answer is given up on quickly.
        return Config(connect_timeout=3, read_timeout=10, retries={"total_max_attempts": 2, "mode": "standard"})

    def _ec2(self):
        if self._client is None:
            import boto3
            self._client = boto3.client("ec2", region_name=self.region, config=self._config())
        return self._client

    def _asg(self):
        if self._autoscaling is None:
            import boto3
            self._autoscaling = boto3.client("autoscaling", region_name=self.region, config=self._config())
        return self._autoscaling

    # --- what a cluster's Terraform made, found by the names it gives them ---

    def reservations(self, name):
        found = self._ec2().describe_capacity_reservations(Filters=[
            {"Name": "tag:Name", "Values": [name]}, {"Name": "state", "Values": ["active", "pending"]}])
        return [r["CapacityReservationId"] for r in found["CapacityReservations"]]

    def launch_templates(self, name):
        found = self._ec2().describe_launch_templates(Filters=[{"Name": "launch-template-name", "Values": [name]}])
        return [t["LaunchTemplateId"] for t in found["LaunchTemplates"]]

    def security_groups(self, name, vpc_id):
        found = self._ec2().describe_security_groups(Filters=[
            {"Name": "group-name", "Values": [name]}, {"Name": "vpc-id", "Values": [vpc_id]}])
        return [g["GroupId"] for g in found["SecurityGroups"]]

    def groups(self, name):
        found = self._asg().describe_auto_scaling_groups(AutoScalingGroupNames=[name])
        return [g["AutoScalingGroupName"] for g in found["AutoScalingGroups"]]

    # --- one machine ---

    def instance_of(self, node):
        """The running instance behind a node. On EKS a node is named by its instance's private DNS name."""
        found = self._ec2().describe_instances(Filters=[
            {"Name": "private-dns-name", "Values": [node]},
            {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]}])
        ids = [i["InstanceId"] for r in found["Reservations"] for i in r["Instances"]]
        return ids[0] if ids else None

    def group_of(self, instance_id):
        found = self._asg().describe_auto_scaling_instances(InstanceIds=[instance_id])["AutoScalingInstances"]
        return found[0]["AutoScalingGroupName"] if found else None

    def terminate(self, instance_id):
        """Terminate this instance and shrink its group by one, so no replacement is launched."""
        self._asg().terminate_instance_in_auto_scaling_group(InstanceId=instance_id, ShouldDecrementDesiredCapacity=True)

    def _pages(self, operation, key, **arguments):
        try:
            return [item for page in self._ec2().get_paginator(operation).paginate(**arguments) for item in page[key]]
        except Exception as e:      # botocore's errors, or no credentials: all mean the same to the caller
            raise CatalogueError(str(e)) from None

    def types(self, family):
        found = self._pages("describe_instance_types", "InstanceTypes",
                            Filters=[{"Name": "instance-type", "Values": [f"{family}.*"]}])
        out = []
        for t in found:
            storage = t.get("InstanceStorageInfo") or {}
            disk = (storage.get("Disks") or [{}])[0]
            out.append(InstanceType(
                name=t["InstanceType"], family=family, vcpus=t["VCpuInfo"]["DefaultVCpus"],
                memory_mib=t["MemoryInfo"]["SizeInMiB"], arch=t["ProcessorInfo"]["SupportedArchitectures"][0],
                disks=disk.get("Count", 0), disk_gb=disk.get("SizeInGB", 0),
                nvme=storage.get("NvmeSupport") in ("required", "supported"), metal=bool(t.get("BareMetal"))))
        return out

    def offered_zones(self, machine_type):
        found = self._pages("describe_instance_type_offerings", "InstanceTypeOfferings", LocationType="availability-zone",
                            Filters=[{"Name": "instance-type", "Values": [machine_type]}])
        return {o["Location"] for o in found}


class FixtureEc2:
    """A recording of the EC2 API for four families, for CM_FAKE=1 and the tests."""

    def __init__(self):
        with open(os.path.join(os.path.dirname(__file__), "ec2_fixture.json")) as f:
            self._data = json.load(f)

    def types(self, family):
        return [InstanceType(family=family, **t) for t in self._data["types"] if t["name"].startswith(f"{family}.")]

    def offered_zones(self, machine_type):
        return set(self._data["zones"])


def subnet_map(settings):
    """The install's private subnet in each zone, from zone=subnet-id pairs."""
    return dict(pair.strip().split("=", 1) for pair in settings.subnet_ids.split(",") if "=" in pair)


class Aws(Cloud):
    internal_lb_annotations = {"service.beta.kubernetes.io/aws-load-balancer-internal": "true"}   # the built-in AWS integration's; it places the load balancer in subnets tagged kubernetes.io/role/internal-elb
    name = "aws"
    zone_re = re.compile(r"^[a-z]+(-[a-z0-9]+)*-[0-9]+[a-z]$")   # us-east-2a, us-gov-west-1a, us-east-1-bos-1a
    stockout_markers = ("InsufficientInstanceCapacity",)
    reservation_address = "aws_ec2_capacity_reservation.brokers"

    def __init__(self, ec2, families, ttl_s=3600, clock=time.monotonic):
        self.ec2, self.families, self.ttl_s, self._clock = ec2, list(families), ttl_s, clock
        self._cache = {}      # key -> (read at, what EC2 returned, or the CatalogueError it raised)

    def _cached(self, key, read):
        hit = self._cache.get(key)
        if hit:
            failed = isinstance(hit[1], CatalogueError)
            if self._clock() - hit[0] < (FAILURE_TTL_S if failed else self.ttl_s):
                if failed:
                    raise hit[1]
                return hit[1]
        try:
            found = read()
        except CatalogueError as e:
            self._cache[key] = (self._clock(), e)
            raise
        self._cache[key] = (self._clock(), found)
        return found

    def _family(self, family):
        return self._cached(family, lambda: sorted(self.ec2.types(family), key=lambda t: (t.vcpus, t.memory_mib, t.name)))

    def sizes(self, family):
        """The sizes of a family a broker can run on: local NVMe disks, and not bare metal."""
        return [t for t in self._family(family) if t.usable]

    def spec(self, machine_type):
        family = family_of(machine_type)
        try:
            found = {t.name: t for t in self._family(family)}
        except CatalogueError as e:
            raise DefinitionError(f"the EC2 catalogue could not be read, so {machine_type} cannot be checked: {e}") from None
        t = found.get(machine_type)
        if t is None:
            raise DefinitionError(f"EC2 has no instance type {machine_type} in this region")
        if t.metal:
            raise DefinitionError(f"{machine_type} is a bare-metal size, which is not supported")
        if not t.usable:
            raise DefinitionError(f"{machine_type} has no local NVMe disks")
        return t

    def fixed_disks(self, machine_type):
        return self.spec(machine_type).disks

    def record(self, machine_type):
        return asdict(self.spec(machine_type))

    def derive(self, machine_type, disks, recorded=None):
        t = InstanceType(**recorded) if recorded and recorded.get("name") == machine_type else self.spec(machine_type)
        if disks is not None and disks != t.disks:
            raise DefinitionError(f"{machine_type} comes with {t.disks} local NVMe disk(s); the count cannot be chosen")
        raw_gb = t.disks * t.disk_gb
        return Derived(
            vcpus=t.vcpus, cores=max(1, t.vcpus - 2), memory_gi=math.floor(t.memory_mib / 1024 * MEMORY_SHARE),
            raw_gb=raw_gb, pvc_gi=math.floor(raw_gb * 10**9 / 2**30 * VOLUME_SHARE),   # EC2's GB are 10^9 bytes; a claim's Gi are 2^30
            disks=t.disks, disk_gb=t.disk_gb, arch=t.arch)

    def meta(self):
        try:
            return {"families": [{"name": f, "sizes": [self.size_dict(t) for t in self.sizes(f)]} for f in self.families]}
        except CatalogueError as e:
            return {"families": [], "catalogue_error": str(e)}

    @staticmethod
    def size_dict(t):
        return {"type": t.name, "vcpus": t.vcpus, "memory_gib": t.memory_mib // 1024, "arch": t.arch,
                "disks": t.disks, "disk_gb": t.disk_gb}

    def tf_variables(self, settings, definition, zones, nodeport):
        s, d = settings, definition
        subnets = subnet_map(s)
        return {
            # A zone the install has no subnet in is left out of subnet_ids; the module then refuses it by name.
            "region": s.region, "zones": list(zones), "vpc_id": s.vpc_id,
            "subnet_ids": {z: subnets[z] for z in zones if subnets.get(z)},
            "host_cluster": s.host_cluster, "node_instance_profile": s.node_instance_profile,
            "host_security_group": s.host_security_group,
            "cluster_name": d.name, "instance_type": d.machine_type,
            "architecture": (getattr(d, "machine", None) or {}).get("arch") or self.spec(d.machine_type).arch,
            "broker_count": d.brokers, "kafka_nodeport": nodeport, "client_cidrs": d.client_cidrs,
        }

    def backend_config(self, bucket, cluster, region=""):
        return [f"-backend-config=bucket={bucket}", f"-backend-config=key=clusters/{cluster}/terraform.tfstate",
                f"-backend-config=region={region}"]

    def candidate_zones(self, settings, machine_type):
        try:
            offered = self._cached(("zones", machine_type), lambda: self.ec2.offered_zones(machine_type))
        except CatalogueError:
            return list(settings.zone_list)      # not knowing is no reason to refuse; the reservation will say
        return [z for z in settings.zone_list if z in offered]

    def three_zones(self, settings, zones=None, machine_type=None):
        reason = super().three_zones(settings, zones, machine_type)
        if reason or not zones:
            return reason
        subnets = subnet_map(settings)
        missing = [z for z in zones if not subnets.get(z)]
        if missing:
            return f"this install has no private subnet in {', '.join(missing)}"
        if machine_type:
            try:
                offered = self._cached(("zones", machine_type), lambda: self.ec2.offered_zones(machine_type))
            except CatalogueError:
                return None                      # not knowing is no reason to refuse; the reservations will say
            absent = [z for z in zones if z not in offered]
            if absent:
                return f"{machine_type} is not offered in {', '.join(absent)}"
        return None

    def zone_problems(self, settings):
        subnets = subnet_map(settings)
        return {z: "this install has no private subnet in it" for z in settings.zone_list if not subnets.get(z)}

    def import_ids(self, variables):
        """AWS names most things with generated IDs, so what a cut-off run left behind is looked up by the name
        Terraform gave it. Only what exists is returned."""
        prefix = f"cm-{variables['cluster_name']}"
        found = {"aws_security_group.brokers": self.ec2.security_groups(prefix, variables["vpc_id"])}
        for zone in variables["zones"]:           # a reservation, launch template and group per zone
            here = f"{prefix}-{zone}"
            found[f'{self.reservation_address}["{zone}"]'] = self.ec2.reservations(f"{here}-brokers")
            found[f'aws_launch_template.brokers["{zone}"]'] = self.ec2.launch_templates(here)
            found[f'aws_autoscaling_group.brokers["{zone}"]'] = self.ec2.groups(here)
        many = [(address, ids) for address, ids in found.items() if len(ids) > 1]
        if many:
            address, ids = many[0]
            what = "capacity reservations" if address.startswith(self.reservation_address) else f"resources for {address}"
            raise RuntimeError(f"{len(ids)} {what} are named for this cluster ({', '.join(ids)}); "
                               "cancel the one that is not in use, then retry")
        return {address: ids[0] for address, ids in found.items() if ids}

    def held_description(self, name, zones):
        return (f"the capacity reservations tagged {', '.join(f'cm-{name}-{z}-brokers' for z in zones)}, and any "
                f"instances of the Auto Scaling groups {', '.join(f'cm-{name}-{z}' for z in zones)}")

    async def delete_node(self, settings, zone, node, emit, provider_id=None):
        await asyncio.to_thread(self._delete_node, node, emit)

    def _delete_node(self, node, emit):
        instance = self.ec2.instance_of(node)
        if instance is None:
            emit(f"{node} no longer exists")
            return
        group = self.ec2.group_of(instance)
        if not group or not group.startswith("cm-"):
            raise RuntimeError(f"{node} ({instance}) is not in a cluster's Auto Scaling group "
                               f"({group or 'no group'}), so it is not terminated")
        self.ec2.terminate(instance)
        emit(f"{node}: termination of {instance} requested from {group}; the group shrinks by one")
