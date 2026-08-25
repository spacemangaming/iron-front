"""Plan 2.3b: smoke occlusion geometry.

The accessibility constraints here are properties, not preferences, so
they get tests rather than a comment.
"""
from __future__ import annotations

from iron_front.common.smoke import (
    MAX_OCCLUSION,
    SmokeCloud,
    occlusion_between,
)


def cloud(x=0.0, y=0.0, z=0.0, radius=10.0) -> SmokeCloud:
    return SmokeCloud(cloud_id=1, x=x, y=y, z=z, radius=radius, expires_at=0.0)


def test_no_clouds_means_no_occlusion():
    assert occlusion_between((0, 0, 0), (50, 0, 0), []) == 0.0


def test_a_cloud_off_to_one_side_does_nothing():
    """Smoke has to occlude a *path*, not a radius around the listener --
    otherwise a cloud you deliberately walked around would still deafen
    you."""
    assert occlusion_between((0, 0, 0), (50, 0, 0), [cloud(x=0, y=80)]) == 0.0


def test_a_cloud_on_the_path_muffles():
    amount = occlusion_between((0, 0, 0), (50, 0, 0), [cloud(x=25, y=0)])
    assert amount > 0


def test_smoke_never_fully_silences_a_sound():
    """The core accessibility constraint: hearing is the whole interface,
    so a cloud may degrade certainty but must never remove the signal."""
    huge = cloud(x=25, radius=500)
    assert occlusion_between((0, 0, 0), (50, 0, 0), [huge]) <= MAX_OCCLUSION
    assert MAX_OCCLUSION < 1.0


def test_more_of_the_path_in_smoke_means_more_muffling():
    partial = occlusion_between((0, 0, 0), (50, 0, 0), [cloud(x=45, radius=6)])
    thorough = occlusion_between((0, 0, 0), (50, 0, 0), [cloud(x=25, radius=30)])
    assert thorough > partial


def test_overlapping_clouds_do_not_stack_past_the_cap():
    """Two grenades in one doorway shouldn't be twice as deafening as
    one."""
    one = occlusion_between((0, 0, 0), (50, 0, 0), [cloud(x=25, radius=40)])
    many = occlusion_between(
        (0, 0, 0),
        (50, 0, 0),
        [cloud(x=25, radius=40), cloud(x=25, radius=40), cloud(x=25, radius=40)],
    )
    assert many == one <= MAX_OCCLUSION


def test_occlusion_is_symmetric():
    """Standing in smoke muffles what you hear by exactly as much as it
    muffles you to everyone else -- the cover it gives you costs you
    something."""
    clouds = [cloud(x=25, radius=8)]
    there = occlusion_between((0, 0, 0), (50, 0, 0), clouds)
    back = occlusion_between((50, 0, 0), (0, 0, 0), clouds)
    assert there == back


def test_standing_inside_a_cloud_still_lets_distant_sound_through():
    """Being enveloped shouldn't be worse than the cap."""
    amount = occlusion_between((0, 0, 0), (100, 0, 0), [cloud(x=0, radius=10)])
    assert 0 < amount <= MAX_OCCLUSION


def test_cloud_dicts_work_the_same_as_objects():
    """The client receives clouds as wire dicts, the server holds
    objects; both must produce the same answer."""
    as_object = occlusion_between((0, 0, 0), (50, 0, 0), [cloud(x=25, radius=8)])
    as_dict = occlusion_between(
        (0, 0, 0), (50, 0, 0), [{"x": 25.0, "y": 0.0, "z": 0.0, "radius": 8.0}]
    )
    assert as_object == as_dict


def test_contains_matches_the_sphere():
    c = cloud(x=10, y=10, radius=5)
    assert c.contains(10, 10, 0)
    assert c.contains(14, 10, 0)
    assert not c.contains(20, 10, 0)


def test_state_is_wire_ready():
    assert set(cloud().state()) == {"id", "x", "y", "z", "radius"}
