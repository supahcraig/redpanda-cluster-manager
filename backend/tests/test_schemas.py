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


def test_zones_is_a_list_of_exactly_one_zone_name_or_any():
    assert make(zones=["any"]).zones == ["any"]
    assert make(zones=["us-central1-c"]).zones == ["us-central1-c"]
    with pytest.raises(ValidationError):
        make(zones=[])
    with pytest.raises(ValidationError, match="multi-zone"):
        make(zones=["us-central1-a", "us-central1-b"])
    with pytest.raises(ValidationError):
        make(zones=["US Central"])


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
