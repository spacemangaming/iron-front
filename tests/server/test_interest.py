from __future__ import annotations

from iron_front.server.entity import Entity
from iron_front.server.interest import GRID_SIZE, InterestGrid, bucket_of


def make(entity_id, x, y):
    return Entity(entity_id=entity_id, x=x, y=y)


def test_bucket_of_groups_nearby_points():
    assert bucket_of(0, 0) == bucket_of(GRID_SIZE - 1, GRID_SIZE - 1)
    assert bucket_of(0, 0) != bucket_of(GRID_SIZE, 0)


def test_bucket_of_handles_negative_coordinates():
    assert bucket_of(-1, -1) == (-1, -1)


def test_viewer_always_sees_self():
    grid = InterestGrid(radius=1.0)
    e = make(1, 100, 100)
    grid.rebuild([e])
    assert grid.visible_to(e) == [e]


def test_sees_nearby_entity_within_radius():
    grid = InterestGrid(radius=30.0)
    a = make(1, 0, 0)
    b = make(2, 10, 0)
    grid.rebuild([a, b])
    visible_ids = {e.entity_id for e in grid.visible_to(a)}
    assert visible_ids == {1, 2}


def test_does_not_see_far_entity_outside_radius():
    grid = InterestGrid(radius=30.0)
    a = make(1, 0, 0)
    b = make(2, 200, 200)
    grid.rebuild([a, b])
    visible_ids = {e.entity_id for e in grid.visible_to(a)}
    assert visible_ids == {1}


def test_entity_just_inside_radius_boundary_is_visible():
    grid = InterestGrid(radius=10.0)
    a = make(1, 0, 0)
    b = make(2, 9.9, 0)
    grid.rebuild([a, b])
    assert 2 in {e.entity_id for e in grid.visible_to(a)}


def test_entity_just_outside_radius_boundary_is_not_visible():
    grid = InterestGrid(radius=10.0)
    a = make(1, 0, 0)
    b = make(2, 10.1, 0)
    grid.rebuild([a, b])
    assert 2 not in {e.entity_id for e in grid.visible_to(a)}


def test_symmetry_visibility_is_mutual_at_same_radius():
    grid = InterestGrid(radius=15.0)
    a = make(1, 0, 0)
    b = make(2, 10, 0)
    grid.rebuild([a, b])
    a_sees_b = 2 in {e.entity_id for e in grid.visible_to(a)}
    b_sees_a = 1 in {e.entity_id for e in grid.visible_to(b)}
    assert a_sees_b and b_sees_a


def test_many_entities_across_multiple_buckets():
    grid = InterestGrid(radius=5.0)
    entities = [make(i, i * GRID_SIZE * 3, 0) for i in range(10)]  # far apart
    grid.rebuild(entities)
    for e in entities:
        visible_ids = {v.entity_id for v in grid.visible_to(e)}
        assert visible_ids == {e.entity_id}  # only sees itself, all others far away


def test_rebuild_clears_stale_entities():
    grid = InterestGrid(radius=30.0)
    a = make(1, 0, 0)
    b = make(2, 5, 0)
    grid.rebuild([a, b])
    assert len(grid.visible_to(a)) == 2

    grid.rebuild([a])  # b despawned
    assert len(grid.visible_to(a)) == 1
