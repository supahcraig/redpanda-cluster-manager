import pytest
from ports import FIRST, LAST, NoPortsLeft, allocate


def test_first_port():
    assert allocate(set()) == 31100 == FIRST


def test_allocate_lowest_free():
    assert allocate({31100, 31101}) == 31102
    assert allocate({31100, 31102}) == 31101


def test_allocate_none_left():
    with pytest.raises(NoPortsLeft):
        allocate(set(range(FIRST, LAST + 1)))
