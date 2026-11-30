import pytest
from shapes import DefinitionError, allowed_disks, derive, machine_sizes


def test_derive_n2d16_4_disks():
    d = derive("n2d-standard-16", 4)
    assert (d.vcpus, d.cores, d.memory_gi, d.raw_gb, d.pvc_gi) == (16, 14, 48, 1500, 1470)


def test_derive_n2d8_2_disks():
    d = derive("n2d-standard-8", 2)
    assert (d.cores, d.memory_gi, d.pvc_gi) == (6, 24, 735)


def test_single_disk_is_allowed_on_small_sizes():
    assert derive("n2d-standard-8", 1).pvc_gi == 367


def test_the_smallest_machine_still_gives_redpanda_a_core():
    assert derive("n2d-standard-2", 1).cores == 1 and derive("n2d-standard-4", 1).cores == 2


def test_rejects_other_families():
    for m in ("n2-standard-16", "n2d-highmem-16", "c4a-standard-16"):
        with pytest.raises(DefinitionError, match=m):
            derive(m, 2)


def test_rejects_a_size_gcp_does_not_have():
    with pytest.raises(DefinitionError, match="n2d-standard-12"):
        derive("n2d-standard-12", 2)


def test_rejects_disk_count_gcp_does_not_offer():
    with pytest.raises(DefinitionError, match="1, 2, 4, 8, 16, 24"):
        derive("n2d-standard-16", 6)


def test_rejects_one_disk_on_32_vcpus():
    with pytest.raises(DefinitionError):
        derive("n2d-standard-32", 1)


def test_machine_sizes_are_every_size_in_the_table():
    assert machine_sizes() == [2, 4, 8, 16, 32, 48, 64, 80, 96, 128, 224]
    assert allowed_disks(16) == (1, 2, 4, 8, 16, 24) and allowed_disks(12) is None
