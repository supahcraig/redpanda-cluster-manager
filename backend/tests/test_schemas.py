import pytest
from pydantic import ValidationError
from schemas import ClusterDefinition

BASE = dict(name="t1", machine_type="n2d-standard-16", brokers=3, disks=4, zones=["us-central1-c"],
            redpanda_version="v26.3.1", client_cidrs=["10.1.0.0/16"])


def make(**kw):
    return ClusterDefinition(**{**BASE, **kw})


def test_defaults():
    d = make()
    assert d.storage_type == "local-nvme" and d.cluster_properties == {} and d.overrides == {}
    assert d.cores is None and d.memory_gi is None


def test_name_is_a_short_dns_label():
    for ok in ("t1", "kafka-etl-a", "a" * 20):
        assert make(name=ok).name == ok
    for bad in ("", "A", "-a", "a-", "a_b", "1a", "a" * 21):
        with pytest.raises(ValidationError):
            make(name=bad)


def test_one_broker_is_valid():
    assert make(brokers=1).brokers == 1
    with pytest.raises(ValidationError):
        make(brokers=0)


def test_storage_type_only_local_nvme():
    with pytest.raises(ValidationError, match="local-nvme"):
        make(storage_type="pd-ssd")


def test_zones_is_one_zone_any_or_three_zones():
    assert make(zones=["any"]).zones == ["any"]
    assert make(zones=["us-central1-c"]).zones == ["us-central1-c"]
    three = ["us-central1-a", "us-central1-b", "us-central1-c"]
    assert make(zones=three, brokers=6).zones == three
    with pytest.raises(ValidationError, match="exactly one zone, or exactly three"):
        make(zones=[])
    with pytest.raises(ValidationError, match="exactly one zone, or exactly three"):
        make(zones=["us-central1-a", "us-central1-b"])
    with pytest.raises(ValidationError, match="exactly one zone, or exactly three"):
        make(zones=three + ["us-central1-f"])
    with pytest.raises(ValidationError, match="exactly one zone, or exactly three"):
        make(zones=["any", "us-central1-a", "us-central1-b"])     # there is no "any three zones"
    with pytest.raises(ValidationError):
        make(zones=["US Central"])


def test_three_zones_must_be_different():
    with pytest.raises(ValidationError, match="listed twice"):
        make(zones=["us-central1-a", "us-central1-a", "us-central1-c"])


def test_three_zones_need_a_multiple_of_three_brokers():
    three = ["us-central1-a", "us-central1-b", "us-central1-c"]
    assert make(zones=three, brokers=3).brokers == 3
    with pytest.raises(ValidationError, match="multiple of 3"):
        make(zones=three, brokers=4)
    assert make(zones=["us-central1-a"], brokers=4).brokers == 4     # one zone: any count


def test_client_cidrs_must_parse():
    with pytest.raises(ValidationError, match="10.1.0.0/33"):
        make(client_cidrs=["10.1.0.0/33"])


def test_shape_is_checked():
    with pytest.raises(ValidationError, match="1, 2, 4, 8, 16, 24"):
        make(disks=6)


def test_core_and_memory_overrides_must_be_positive():
    assert make(cores=8, memory_gi=32).cores == 8
    with pytest.raises(ValidationError):
        make(cores=0)
