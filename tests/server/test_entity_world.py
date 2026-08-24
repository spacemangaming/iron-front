from __future__ import annotations

import pytest

from iron_front.common.mapformat import parse_map
from iron_front.server.entity import FOOTSTEP_STEP_DISTANCE, EntityState, World

SYNTHETIC_MAP_TEXT = """\
mapname:synthetic
maxx:50
maxy:50
maxz:20
platform:0:50:0:50:0:grass
platform:20:22:0:50:0:8:wallbrick
platform:30:40:30:40:5:5:roof
staircase:10:20:0:0:0:5:metal:x:0
spawn:5:5:0
spawn:45:45:0
"""
# `roof` sits at (30-40, 30-40) -- well away from the spawn points and the
# x=20-22 wall's approach path -- since platform_at() resolves overlapping
# footprints by topmost z regardless of the entity's current height (a
# documented single-story simplification), placing it near the spawn made
# ordinary ground movement near (5,5) spuriously resolve to the roof's
# height instead of grass.


def synthetic_map():
    return parse_map(SYNTHETIC_MAP_TEXT)


@pytest.fixture
def world():
    return World(map_data=synthetic_map())


def test_spawn_alternates_between_configured_points(world):
    e1 = world.spawn()
    e2 = world.spawn()
    e3 = world.spawn()
    assert (e1.x, e1.y) == (5, 5)
    assert (e2.x, e2.y) == (45, 45)
    assert (e3.x, e3.y) == (5, 5)


def test_apply_move_on_open_ground_succeeds(world):
    e = world.spawn()
    result = world.apply_move(e.entity_id, 1.0, 0.0)
    assert result.moved is True
    assert result.tiletype == "grass"
    assert e.x == pytest.approx(6.0)


class TestFootstepThrottling:
    """A footstep event shouldn't fire on every successful move tick --
    that sounded like a machine-gun rattle rather than footsteps when
    actually heard live. Only once accumulated distance crosses
    FOOTSTEP_STEP_DISTANCE."""

    def test_first_move_past_the_threshold_triggers_a_footstep(self, world):
        # FOOTSTEP_STEP_DISTANCE (2.2) now exceeds MAX_MOVE_PER_TICK (2.0),
        # so crossing it always takes at least two ticks -- a single
        # over-threshold apply_move call would just get rate-limited,
        # which is also true of any real client (it never sends a move
        # that big in one intent either).
        e = world.spawn()
        step = 1.5  # under MAX_MOVE_PER_TICK; two of these cross FOOTSTEP_STEP_DISTANCE
        world.apply_move(e.entity_id, step, 0.0)
        world.reset_tick_budgets()
        result = world.apply_move(e.entity_id, step, 0.0)
        assert result.footstep is True

    def test_small_move_below_threshold_does_not_trigger_a_footstep(self, world):
        e = world.spawn()
        result = world.apply_move(e.entity_id, 0.1, 0.0)
        assert result.footstep is False

    def test_accumulated_small_moves_eventually_trigger_a_footstep(self, world):
        e = world.spawn()
        step = 0.1
        results = []
        for _ in range(40):
            world.reset_tick_budgets()
            results.append(world.apply_move(e.entity_id, step, 0.0))
        assert any(r.footstep for r in results)
        first_footstep_index = next(i for i, r in enumerate(results) if r.footstep)
        # Cross-checked against a plain float accumulation of the same
        # steps rather than a hand-computed constant, so this doesn't
        # silently stop testing the actual threshold comparison the next
        # time FOOTSTEP_STEP_DISTANCE is retuned.
        total = 0.0
        expected_index = next(
            i for i in range(40) if (total := total + step) >= FOOTSTEP_STEP_DISTANCE
        )
        assert first_footstep_index == expected_index

    def test_footstep_cadence_repeats_over_a_long_walk(self, world):
        e = world.spawn()
        step = 0.1
        iterations = 100
        footstep_count = 0
        for _ in range(iterations):
            world.reset_tick_budgets()
            if world.apply_move(e.entity_id, step, 0.0).footstep:
                footstep_count += 1
        assert footstep_count == int(iterations * step / FOOTSTEP_STEP_DISTANCE)

    def test_remainder_distance_carries_over_not_reset_to_zero(self, world):
        # Exactly crossing the threshold triggers with 0 remainder; the
        # next stride starts fresh from 0, so covering
        # FOOTSTEP_STEP_DISTANCE again right after should trigger a
        # footstep both times, not just the first. Each stride is split
        # across two ticks to stay under MAX_MOVE_PER_TICK.
        e = world.spawn()
        half = FOOTSTEP_STEP_DISTANCE / 2

        def one_stride():
            world.apply_move(e.entity_id, half, 0.0)
            world.reset_tick_budgets()
            result = world.apply_move(e.entity_id, half, 0.0)
            world.reset_tick_budgets()
            return result

        r1 = one_stride()
        r2 = one_stride()
        assert r1.footstep is True
        assert r2.footstep is True

    def test_falling_does_not_accumulate_footstep_distance(self, world):
        e = world.spawn()
        e.x, e.y, e.z = 39.0, 35.0, 5.0  # near the edge of the raised roof platform
        result = world.apply_move(e.entity_id, 2.0, 0.0)  # steps off, starts falling
        assert result.footstep is False
        assert e.airborne is True
        assert e.distance_since_footstep == 0.0  # falling shouldn't count as a stride

    def test_respawn_resets_the_stride_accumulator(self, world):
        from iron_front.server.combat.damage import respawn

        e = world.spawn()
        e.distance_since_footstep = 0.5
        respawn(world, e)
        assert e.distance_since_footstep == 0.0


def test_apply_move_into_wall_is_blocked(world):
    e = world.spawn()  # at (5, 5)
    # walk toward the wall at x=20-22
    for _ in range(20):
        world.reset_tick_budgets()
        world.apply_move(e.entity_id, 1.0, 0.0)
    result = world.apply_move(e.entity_id, 1.0, 0.0)
    assert result.blocked is True
    assert e.x < 20


def test_apply_move_respects_per_tick_budget(world):
    e = world.spawn()
    r1 = world.apply_move(e.entity_id, 1.5, 0.0)
    assert r1.moved is True
    r2 = world.apply_move(e.entity_id, 1.0, 0.0)  # would exceed MAX_MOVE_PER_TICK (2.0)
    assert r2.rate_limited is True
    assert e.x == pytest.approx(6.5)  # only the first move applied


def test_sprint_allows_a_larger_per_tick_budget(world):
    e = world.spawn()
    # 2.5 exceeds the normal MAX_MOVE_PER_TICK (2.0) but is within the
    # sprint-scaled budget (2.0 * SPRINT_SPEED_MULTIPLIER == 3.6)
    r = world.apply_move(e.entity_id, 2.5, 0.0, sprint=True)
    assert r.moved is True


def test_sprint_budget_still_has_a_ceiling(world):
    e = world.spawn()
    r = world.apply_move(e.entity_id, 10.0, 0.0, sprint=True)
    assert r.rate_limited is True


def test_reset_tick_budgets_allows_movement_again(world):
    e = world.spawn()
    world.apply_move(e.entity_id, 1.5, 0.0)
    world.reset_tick_budgets()
    r = world.apply_move(e.entity_id, 1.5, 0.0)
    assert r.moved is True


def test_dead_entity_cannot_move(world):
    e = world.spawn()
    e.state = EntityState.DEAD
    result = world.apply_move(e.entity_id, 1.0, 0.0)
    assert result.moved is False


def test_step_up_too_high_is_blocked(world):
    e = world.spawn()
    e.x, e.y, e.z = 29.0, 35.0, 0.0
    result = world.apply_move(e.entity_id, 1.0, 0.0)  # into the raised roof platform (z=5)
    assert result.blocked is True


def test_stepping_off_a_ledge_starts_falling(world):
    e = world.spawn()
    e.x, e.y, e.z = 39.0, 35.0, 5.0  # near the edge of the raised roof platform
    result = world.apply_move(e.entity_id, 2.0, 0.0)  # step off onto ground-level grass
    assert result.moved is True
    assert e.airborne is True
    assert e.z == pytest.approx(5.0)  # gravity_tick carries it down, not an instant snap


def test_gravity_tick_brings_falling_entity_to_ground(world):
    e = world.spawn()
    e.x, e.y, e.z = 25.0, 25.0, 5.0
    e.airborne = True
    for _ in range(60):  # plenty of ticks at 1/20s to fall 5 units
        world.gravity_tick(1 / 20)
    assert e.airborne is False
    assert e.z == pytest.approx(0.0, abs=0.01)


def test_jump_arcs_up_then_lands(world):
    e = world.spawn()
    assert world.start_jump(e.entity_id) is True
    heights = []
    for _ in range(80):
        world.gravity_tick(1 / 20)
        heights.append(e.z)
    assert max(heights) > 0.5  # actually went up
    assert e.airborne is False  # landed by the end
    assert e.z == pytest.approx(0.0, abs=0.01)


def test_cannot_jump_while_airborne(world):
    e = world.spawn()
    world.start_jump(e.entity_id)
    assert world.start_jump(e.entity_id) is False


def test_staircase_auto_climbs(world):
    e = world.spawn()
    e.x, e.y, e.z = 10.0, 0.0, 0.0
    # walk along the staircase's x-axis from x=10 (z=0) toward x=20 (z=5)
    for _ in range(9):
        world.reset_tick_budgets()
        world.apply_move(e.entity_id, 1.0, 0.0)
    assert e.z == pytest.approx(9.0 / 10.0 * 5.0, abs=0.6)
    assert e.airborne is False


def test_snapshot_includes_state_and_facing():
    world = World(map_data=synthetic_map())
    e = world.spawn()
    e.facing = 90.0
    snap = world.snapshot()
    assert snap[0]["facing"] == 90.0
    assert snap[0]["state"] == "alive"
