from __future__ import annotations

import pytest

from iron_front.common.vectors import Vector


def test_as_tuple():
    v = Vector(1.5, 2.5, 3.5)
    assert v.as_tuple() == (1.5, 2.5, 3.5)


def test_rounded():
    v = Vector(1.4, 2.6, -0.5)
    assert v.rounded() == (1, 3, 0)


def test_distance_to():
    a = Vector(0, 0, 0)
    b = Vector(3, 4, 0)
    assert a.distance_to(b) == pytest.approx(5)


def test_immutable():
    v = Vector(1, 2, 3)
    with pytest.raises(AttributeError):
        v.x = 5  # type: ignore[misc]
