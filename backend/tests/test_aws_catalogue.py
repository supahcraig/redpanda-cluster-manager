"""AWS machines: specifications come from the EC2 API (here, a recording of it), never from a table in the code."""
import math
import types

import pytest

from clouds import get_cloud, set_cloud
from clouds.aws import Aws, CatalogueError, Ec2, FixtureEc2, InstanceType
from clouds.base import DefinitionError
from schemas import ClusterDefinition

SETTINGS = types.SimpleNamespace(
    region="us-east-2", vpc_id="vpc-1", host_cluster="cm-host", zone_list=["us-east-2a", "us-east-2b", "us-east-2c"],
    subnet_ids="us-east-2a=subnet-a, us-east-2b=subnet-b,us-east-2c=subnet-c", node_instance_profile="cm-host-brokers",
    host_security_group="sg-host", state_bucket="b")
DEFN = dict(name="t1", machine_type="i4i.4xlarge", brokers=3, disks=1, zones=["us-east-2a"],
            redpanda_version="v26.3.1", client_cidrs=["10.0.0.0/16"])


@pytest.fixture
def aws():
    cloud = Aws(FixtureEc2(), ["m7gd", "i4i"])
    set_cloud(cloud)
    yield cloud
    set_cloud(None)


def test_i4i_4xlarge_spec(aws):
    assert aws.spec("i4i.4xlarge") == InstanceType(name="i4i.4xlarge", family="i4i", vcpus=16, memory_mib=131072,
                                                   arch="x86_64", disks=1, disk_gb=3750, nvme=True, metal=False)


def test_m7gd_16xlarge_is_arm64_with_two_disks(aws):
    t = aws.spec("m7gd.16xlarge")
    assert (t.arch, t.disks, t.disk_gb) == ("arm64", 2, 1900)


def test_derive_rules(aws):
    d = aws.derive("i4i.4xlarge", None)
    assert (d.vcpus, d.cores, d.memory_gi, d.raw_gb, d.disks, d.disk_gb, d.arch) == (16, 14, 96, 3750, 1, 3750, "x86_64")
    assert aws.derive("m7gd.large", 1).cores == 1 and aws.derive("m7gd.large", 1).memory_gi == 6
    assert aws.derive("m7gd.16xlarge", 2).raw_gb == 3800 and aws.derive("m7gd.16xlarge", 2).arch == "arm64"


def test_aws_volume_is_in_gib_not_gb(aws):
    """EC2 states disk sizes in GB (10^9 bytes); a claim is in Gi (2^30). A claim for more than the disk holds never binds."""
    assert aws.derive("i4i.4xlarge", 1).pvc_gi == math.floor(3750e9 / 2**30 * 0.98) == 3422
    assert aws.derive("i4i.4xlarge", 1).pvc_gi * 2**30 < 3750e9


def test_metal_and_diskless_sizes_are_not_listed(aws):
    for family in ("i4i", "m7gd"):
        names = [t.name for t in aws.sizes(family)]
        assert names and not any(n.endswith(".metal") for n in names)
    assert [t.name for t in aws.sizes("i4i")][:3] == ["i4i.large", "i4i.xlarge", "i4i.2xlarge"]   # smallest first
    with pytest.raises(DefinitionError, match="bare-metal"):
        aws.derive("i4i.metal", None)


def test_fixed_disks_and_a_wrong_count_is_refused(aws):
    assert aws.fixed_disks("i4i.4xlarge") == 1 and aws.fixed_disks("m7gd.16xlarge") == 2
    with pytest.raises(DefinitionError, match="comes with 1"):
        aws.derive("i4i.4xlarge", 2)


def test_unknown_type_is_refused(aws):
    with pytest.raises(DefinitionError, match="i4i.99xlarge"):
        aws.derive("i4i.99xlarge", None)
    with pytest.raises(DefinitionError, match="family.size"):
        aws.derive("n2d-standard-8", 2)


def test_a_type_outside_the_listed_families_still_derives(aws):
    """Removing a family from the list does not break clusters already defined with it."""
    assert "i3en" not in aws.families
    assert aws.derive("i3en.xlarge", None).disks == 1


class Counting(FixtureEc2):
    calls = 0

    def types(self, family):
        self.calls += 1
        return super().types(family)


def test_catalogue_is_cached():
    clock = [0.0]
    ec2 = Counting()
    aws = Aws(ec2, ["i4i"], ttl_s=3600, clock=lambda: clock[0])
    aws.sizes("i4i"), aws.sizes("i4i"), aws.derive("i4i.large", None)
    assert ec2.calls == 1
    clock[0] = 3601
    aws.sizes("i4i")
    assert ec2.calls == 2


class Broken:
    def types(self, family):
        raise CatalogueError("AccessDenied: not authorized to perform ec2:DescribeInstanceTypes")

    def offered_zones(self, machine_type):
        raise CatalogueError("AccessDenied")


def test_catalogue_failure_is_reported():
    aws = Aws(Broken(), ["i4i"])
    meta = aws.meta()
    assert meta["families"] == [] and "AccessDenied" in meta["catalogue_error"]
    with pytest.raises(DefinitionError, match="could not be read.*AccessDenied"):
        aws.derive("i4i.large", None)


def test_meta_lists_each_family_with_its_sizes(aws):
    meta = aws.meta()
    assert [f["name"] for f in meta["families"]] == ["m7gd", "i4i"] and "catalogue_error" not in meta
    i4i = meta["families"][1]["sizes"]
    assert i4i[3] == {"type": "i4i.4xlarge", "vcpus": 16, "memory_gib": 128, "arch": "x86_64", "disks": 1, "disk_gb": 3750}


def test_zone_names_follow_the_cloud_aws(aws):
    ClusterDefinition(**DEFN)
    with pytest.raises(ValueError, match="not a zone name"):
        ClusterDefinition(**{**DEFN, "zones": ["us-central1-a"]})


def test_aws_tf_variables(aws):
    assert aws.tf_variables(SETTINGS, ClusterDefinition(**DEFN), ["us-east-2b"], 31100) == {
        "region": "us-east-2", "zones": ["us-east-2b"], "vpc_id": "vpc-1", "subnet_ids": {"us-east-2b": "subnet-b"},
        "host_cluster": "cm-host",
        "node_instance_profile": "cm-host-brokers", "host_security_group": "sg-host", "cluster_name": "t1",
        "instance_type": "i4i.4xlarge", "architecture": "x86_64", "broker_count": 3, "kafka_nodeport": 31100,
        "client_cidrs": ["10.0.0.0/16"]}


def test_aws_tf_variables_carry_a_subnet_for_each_zone_and_leave_out_a_zone_without_one(aws):
    three = aws.tf_variables(SETTINGS, ClusterDefinition(**DEFN), ["us-east-2a", "us-east-2b", "us-east-2c"], 31100)
    assert three["zones"] == ["us-east-2a", "us-east-2b", "us-east-2c"]
    assert three["subnet_ids"] == {"us-east-2a": "subnet-a", "us-east-2b": "subnet-b", "us-east-2c": "subnet-c"}
    # The module's preflight names the zone the install has no subnet in.
    assert aws.tf_variables(SETTINGS, ClusterDefinition(**DEFN), ["us-east-2d"], 31100)["subnet_ids"] == {}


def test_import_ids_name_each_zones_own_resources():
    m = Machines()
    seen = []
    m.describe_auto_scaling_groups = lambda AutoScalingGroupNames: seen.append(AutoScalingGroupNames[0]) or {"AutoScalingGroups": []}
    m.describe_launch_templates = lambda Filters: {"LaunchTemplates": []}
    m.describe_capacity_reservations = lambda Filters: {"CapacityReservations": []}
    machines_cloud(m).import_ids({**VARIABLES, "zones": ["us-east-2a", "us-east-2b", "us-east-2c"]})
    assert seen == ["cm-t1-us-east-2a", "cm-t1-us-east-2b", "cm-t1-us-east-2c"]


def test_aws_backend_config(aws):
    assert aws.backend_config("b", "t1", "us-east-2") == [
        "-backend-config=bucket=b", "-backend-config=key=clusters/t1/terraform.tfstate", "-backend-config=region=us-east-2"]


def test_candidate_zones_leave_out_zones_without_the_type(aws):
    class TwoZones(FixtureEc2):
        def offered_zones(self, machine_type):
            return {"us-east-2a", "us-east-2c"}
    assert Aws(TwoZones(), ["i4i"]).candidate_zones(SETTINGS, "i4i.large") == ["us-east-2a", "us-east-2c"]
    assert aws.candidate_zones(SETTINGS, "i4i.large") == ["us-east-2a", "us-east-2b", "us-east-2c"]


def test_stockout_words(aws):
    assert aws.stockout_markers == ("InsufficientInstanceCapacity",)
    assert aws.reservation_address == "aws_ec2_capacity_reservation.brokers"


class StubClient:
    """What boto3's EC2 client returns, cut down to the fields read."""
    def get_paginator(self, name):
        pages = {
            "describe_instance_types": [{"InstanceTypes": [
                {"InstanceType": "i4i.large", "VCpuInfo": {"DefaultVCpus": 2}, "MemoryInfo": {"SizeInMiB": 16384},
                 "ProcessorInfo": {"SupportedArchitectures": ["x86_64"]}, "BareMetal": False,
                 "InstanceStorageInfo": {"Disks": [{"Count": 1, "SizeInGB": 468, "Type": "ssd"}], "NvmeSupport": "required"}},
                {"InstanceType": "m7g.large", "VCpuInfo": {"DefaultVCpus": 2}, "MemoryInfo": {"SizeInMiB": 8192},
                 "ProcessorInfo": {"SupportedArchitectures": ["arm64"]}, "BareMetal": False}]}],
            "describe_instance_type_offerings": [{"InstanceTypeOfferings": [{"Location": "us-east-2a"}, {"Location": "us-east-2c"}]}],
        }[name]
        return types.SimpleNamespace(paginate=lambda **kw: pages)


def test_the_real_client_reads_the_fields_the_api_returns():
    ec2 = Ec2("us-east-2", client=StubClient())
    found = {t.name: t for t in ec2.types("i4i")}
    assert found["i4i.large"] == InstanceType("i4i.large", "i4i", 2, 16384, "x86_64", 1, 468, True, False)
    assert (found["m7g.large"].disks, found["m7g.large"].nvme) == (0, False)      # no instance storage at all
    assert ec2.offered_zones("i4i.large") == {"us-east-2a", "us-east-2c"}


def test_cm_cloud_aws_selects_it(monkeypatch):
    monkeypatch.setenv("CM_CLOUD", "aws")
    set_cloud(None)
    try:
        assert get_cloud().name == "aws" and get_cloud().families == ["m7gd", "i4i"]
    finally:
        monkeypatch.delenv("CM_CLOUD")
        set_cloud(None)


def test_a_failed_read_is_remembered_briefly_so_every_request_does_not_wait_on_ec2():
    class Failing(Counting):
        def types(self, family):
            self.calls += 1
            raise CatalogueError("timed out")
    clock, ec2 = [0.0], Failing()
    aws = Aws(ec2, ["i4i"], clock=lambda: clock[0])
    for _ in range(3):
        with pytest.raises(DefinitionError):
            aws.derive("i4i.large", None)
    assert ec2.calls == 1
    clock[0] = 31
    assert "timed out" in aws.meta()["catalogue_error"] and ec2.calls == 2


def test_offered_zones_are_cached():
    class CountingZones(FixtureEc2):
        calls = 0

        def offered_zones(self, machine_type):
            self.calls += 1
            return super().offered_zones(machine_type)
    ec2 = CountingZones()
    aws = Aws(ec2, ["i4i"])
    aws.candidate_zones(SETTINGS, "i4i.large"), aws.candidate_zones(SETTINGS, "i4i.large")
    assert ec2.calls == 1


def test_zone_names_of_every_kind_of_aws_region(aws):
    for zone in ("us-east-2a", "us-gov-west-1a", "us-east-1-bos-1a", "ap-southeast-2c"):
        assert aws.zone_re.match(zone), zone
    for zone in ("us-central1-a", "us-east-2", "any zone"):
        assert not aws.zone_re.match(zone), zone


def test_a_recorded_machine_derives_without_ec2(aws):
    recorded = aws.record("m7gd.16xlarge")
    assert recorded["arch"] == "arm64" and recorded["disks"] == 2
    offline = Aws(Broken(), [])
    assert offline.derive("m7gd.16xlarge", 2, recorded=recorded) == aws.derive("m7gd.16xlarge", 2)
    d = ClusterDefinition(**{**DEFN, "machine_type": "m7gd.16xlarge", "disks": None})
    set_cloud(offline)
    assert ClusterDefinition.stored(d.model_dump()).derived().arch == "arm64"
    assert offline.tf_variables(SETTINGS, ClusterDefinition.stored(d.model_dump()), ["us-east-2a"], 31100)["architecture"] == "arm64"


def test_the_real_client_gives_up_quickly():
    config = Ec2("us-east-2")._ec2().meta.config
    assert config.connect_timeout <= 5 and config.read_timeout <= 10 and config.retries["total_max_attempts"] <= 2


# --- the two things the control plane does to AWS outside Terraform: find leftovers to adopt, delete one machine ---

class Machines:
    """Stands in for the EC2 and Auto Scaling APIs."""
    def __init__(self, reservations=(), templates=(), groups=(), security_groups=(), instances=(), in_group=None):
        self.reservations, self.templates, self.groups = list(reservations), list(templates), list(groups)
        self.security_groups, self.instances, self.in_group = list(security_groups), list(instances), in_group
        self.terminated = []

    def describe_capacity_reservations(self, Filters):
        assert {"Name": "tag:Name", "Values": ["cm-t1-us-east-2a-brokers"]} in Filters
        assert {"Name": "state", "Values": ["active", "pending"]} in Filters     # a cancelled one is not adopted
        return {"CapacityReservations": [{"CapacityReservationId": r} for r in self.reservations]}

    def describe_launch_templates(self, Filters):
        assert Filters == [{"Name": "launch-template-name", "Values": ["cm-t1-us-east-2a"]}]
        return {"LaunchTemplates": [{"LaunchTemplateId": t} for t in self.templates]}

    def describe_auto_scaling_groups(self, AutoScalingGroupNames):
        assert AutoScalingGroupNames == ["cm-t1-us-east-2a"]
        return {"AutoScalingGroups": [{"AutoScalingGroupName": g} for g in self.groups]}

    def describe_security_groups(self, Filters):
        assert {"Name": "group-name", "Values": ["cm-t1"]} in Filters and {"Name": "vpc-id", "Values": ["vpc-1"]} in Filters
        return {"SecurityGroups": [{"GroupId": g} for g in self.security_groups]}

    def describe_instances(self, Filters):
        assert {"Name": "private-dns-name", "Values": ["ip-10-3-1-7.us-east-2.compute.internal"]} in Filters
        return {"Reservations": [{"Instances": [{"InstanceId": i} for i in self.instances]}] if self.instances else []}

    def describe_auto_scaling_instances(self, InstanceIds):
        return {"AutoScalingInstances": [{"InstanceId": InstanceIds[0], "AutoScalingGroupName": self.in_group}] if self.in_group else []}

    def terminate_instance_in_auto_scaling_group(self, InstanceId, ShouldDecrementDesiredCapacity):
        self.terminated.append((InstanceId, ShouldDecrementDesiredCapacity))


VARIABLES = {"cluster_name": "t1", "vpc_id": "vpc-1", "zones": ["us-east-2a"]}
NODE = "ip-10-3-1-7.us-east-2.compute.internal"


def machines_cloud(m):
    return Aws(Ec2("us-east-2", client=m, autoscaling=m), ["i4i"])


def test_leftovers_of_a_cut_off_run_are_found_by_name_for_adoption():
    m = Machines(reservations=["cr-0abc"], templates=["lt-0abc"], groups=["cm-t1-us-east-2a"], security_groups=["sg-0abc"])
    assert machines_cloud(m).import_ids(VARIABLES) == {
        'aws_ec2_capacity_reservation.brokers["us-east-2a"]': "cr-0abc", "aws_security_group.brokers": "sg-0abc",
        'aws_launch_template.brokers["us-east-2a"]': "lt-0abc", 'aws_autoscaling_group.brokers["us-east-2a"]': "cm-t1-us-east-2a"}


def test_only_what_exists_is_offered_for_adoption():
    assert machines_cloud(Machines(reservations=["cr-0abc"])).import_ids(VARIABLES) == {'aws_ec2_capacity_reservation.brokers["us-east-2a"]': "cr-0abc"}
    assert machines_cloud(Machines()).import_ids(VARIABLES) == {}


def test_two_reservations_with_the_clusters_name_are_not_guessed_between():
    with pytest.raises(RuntimeError, match="2 capacity reservations.*cr-1.*cr-2"):
        machines_cloud(Machines(reservations=["cr-1", "cr-2"])).import_ids(VARIABLES)


async def test_deleting_a_node_terminates_that_instance_and_shrinks_its_group():
    m, lines = Machines(instances=["i-0abc"], in_group="cm-t1"), []
    await machines_cloud(m).delete_node(SETTINGS, "us-east-2a", NODE, lines.append)
    assert m.terminated == [("i-0abc", True)]
    assert "i-0abc" in lines[-1] and "cm-t1" in lines[-1]


async def test_a_node_whose_machine_is_gone_is_not_an_error():
    m, lines = Machines(), []
    await machines_cloud(m).delete_node(SETTINGS, "us-east-2a", NODE, lines.append)
    assert m.terminated == [] and "no longer exists" in lines[-1]


async def test_a_machine_outside_a_cluster_group_is_never_terminated():
    for group in ("eks-system-1234", None):
        m = Machines(instances=["i-0abc"], in_group=group)
        with pytest.raises(RuntimeError, match="not in a cluster's Auto Scaling group"):
            await machines_cloud(m).delete_node(SETTINGS, "us-east-2a", NODE, lambda line: None)
        assert m.terminated == []


def test_three_zones_need_a_subnet_in_each_and_the_type_offered_in_all_three(aws):
    three = ["us-east-2a", "us-east-2b", "us-east-2c"]
    assert aws.three_zones(SETTINGS, three, "i4i.large") is None

    class TwoZones(FixtureEc2):
        def offered_zones(self, machine_type):
            return {"us-east-2a", "us-east-2c"}
    assert Aws(TwoZones(), ["i4i"]).three_zones(SETTINGS, three, "i4i.large") == "i4i.large is not offered in us-east-2b"
    assert Aws(TwoZones(), ["i4i"]).three_zones(SETTINGS, three) is None        # no machine type: the zones alone
    no_c = types.SimpleNamespace(**{**vars(SETTINGS), "subnet_ids": "us-east-2a=subnet-a,us-east-2b=subnet-b"})
    assert aws.three_zones(no_c, three) == "this install has no private subnet in us-east-2c"
    assert aws.zone_problems(no_c) == {"us-east-2c": "this install has no private subnet in it"}
    assert aws.zone_problems(SETTINGS) == {}
    two = types.SimpleNamespace(**{**vars(SETTINGS), "zone_list": ["us-east-2a", "us-east-2b"]})
    assert "this install has 2 zones" in aws.three_zones(two)


def test_three_zones_are_any_three_of_an_install_with_more(aws):
    six = [f"us-east-2{c}" for c in "abcdef"]
    many = types.SimpleNamespace(**{**vars(SETTINGS), "zone_list": six,
                                    "subnet_ids": ",".join(f"{z}=subnet-{z[-1]}" for z in six)})
    assert aws.three_zones(many) is None
    assert aws.three_zones(many, ["us-east-2d", "us-east-2b", "us-east-2f"]) is None
    only_b = types.SimpleNamespace(**{**vars(many), "subnet_ids": "us-east-2b=subnet-b"})
    assert aws.three_zones(only_b, ["us-east-2d", "us-east-2b", "us-east-2f"]) == \
        "this install has no private subnet in us-east-2d, us-east-2f"


def test_an_unreadable_catalogue_is_no_reason_to_refuse_three_zones(aws):
    class Unreadable(FixtureEc2):
        def offered_zones(self, machine_type):
            raise CatalogueError("throttled")
    assert Aws(Unreadable(), ["i4i"]).three_zones(SETTINGS, ["us-east-2a", "us-east-2b", "us-east-2c"], "i4i.large") is None


def test_a_failed_release_names_each_zones_reservation_and_group(aws):
    said = aws.held_description("t1", ["us-east-2a", "us-east-2b"])
    assert "cm-t1-us-east-2a-brokers" in said and "cm-t1-us-east-2b" in said
