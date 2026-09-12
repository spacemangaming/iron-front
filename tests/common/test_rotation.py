from __future__ import annotations

import math

import pytest

from iron_front.common import rotation
from iron_front.common.rotation import clock_position


def test_cardinal_constants():
    assert rotation.NORTH == 0
    assert rotation.EAST == 90
    assert rotation.SOUTH == 180
    assert rotation.WEST == 270


@pytest.mark.parametrize(
    "facing,expected",
    [
        (0, rotation.NORTH),
        (44, rotation.NORTH),
        (45, rotation.NORTHEAST),
        (90, rotation.EAST),
        (314, rotation.WEST),
        (315, rotation.NORTHWEST),
        (359, rotation.NORTHWEST),
        (-1, -1),
    ],
)
def test_getdir(facing, expected):
    assert rotation.getdir(facing) == expected


def test_dir_to_string():
    assert rotation.dir_to_string(rotation.NORTH) == "north"
    assert rotation.dir_to_string(rotation.SOUTHWEST) == "southwest"


def test_snap_compass_left_from_unaligned_facing():
    assert rotation.snap_compass_left(100) == pytest.approx(90)


def test_snap_compass_right_from_unaligned_facing():
    assert rotation.snap_compass_right(100) == pytest.approx(135)


def test_snap_compass_left_from_exact_notch_still_moves():
    assert rotation.snap_compass_left(90) == pytest.approx(45)


def test_snap_compass_right_from_exact_notch_still_moves():
    assert rotation.snap_compass_right(90) == pytest.approx(135)


def test_snap_compass_left_wraps_below_zero():
    assert rotation.snap_compass_left(0) == pytest.approx(315)


def test_snap_compass_right_wraps_above_360():
    assert rotation.snap_compass_right(315) == pytest.approx(0, abs=1e-9)


def test_turnleft_turnright_wrap():
    assert rotation.turnright(350, 45) == pytest.approx(35)
    assert rotation.turnleft(10, 45) == pytest.approx(325)


def test_move_north_increments_y():
    v = rotation.move(0, 0, 0, rotation.NORTH)
    assert v.x == pytest.approx(0)
    assert v.y == pytest.approx(1)
    assert v.z == 0


def test_move_east_increments_x():
    v = rotation.move(0, 0, 0, rotation.EAST)
    assert v.x == pytest.approx(1)
    assert v.y == pytest.approx(0, abs=1e-9)


def test_move_applies_turn_offset():
    # facing north, turning +90 (right) should move like facing east
    v = rotation.move(0, 0, 0, rotation.NORTH, turn_deg=90)
    assert v.x == pytest.approx(1)
    assert v.y == pytest.approx(0, abs=1e-9)


def test_distance_helpers():
    assert rotation.get_1d_distance(3, 7) == 4
    assert rotation.get_2d_distance(0, 0, 3, 4) == pytest.approx(5)
    assert rotation.get_3d_distance(0, 0, 0, 1, 2, 2) == pytest.approx(3)


def test_calculate_x_y_angle_same_point_is_zero():
    assert rotation.calculate_x_y_angle(5, 5, 5, 5, 123) == 0


def test_calculate_x_y_angle_target_dead_ahead():
    # facing north (0), target directly north -> bearing 0 relative to facing
    assert rotation.calculate_x_y_angle(0, 0, 0, 10, rotation.NORTH) == 0


def test_calculate_x_y_angle_target_directly_right():
    # facing north, target due east -> 90 degrees to the right
    assert rotation.calculate_x_y_angle(0, 0, 10, 0, rotation.NORTH) == 90


def test_calculate_theta_matches_radians():
    assert rotation.calculate_theta(180) == pytest.approx(math.pi)


def test_turn_toward_reaches_target_when_within_max_delta():
    assert rotation.turn_toward(10, 30, 45) == pytest.approx(30)


def test_turn_toward_clamps_to_max_delta_clockwise():
    assert rotation.turn_toward(0, 90, 20) == pytest.approx(20)


def test_turn_toward_clamps_to_max_delta_counterclockwise():
    assert rotation.turn_toward(90, 0, 20) == pytest.approx(70)


def test_turn_toward_picks_the_shorter_direction_across_the_wrap():
    # 350 -> 10 is a 20-degree step forward through 0, not a 340-degree
    # step the other way around.
    assert rotation.turn_toward(350, 10, 45) == pytest.approx(10)


def test_turn_toward_negative_max_delta_behaves_like_its_magnitude():
    assert rotation.turn_toward(0, 90, -20) == pytest.approx(20)


def test_turn_toward_already_on_target_does_not_move():
    assert rotation.turn_toward(45, 45, 30) == pytest.approx(45)


def test_turn_toward_max_delta_of_zero_never_turns():
    assert rotation.turn_toward(10, 300, 0) == pytest.approx(10)


# --- clock positions (Phase 4.3 squad status) --------------------------------


def test_clock_dead_ahead_is_twelve():
    assert clock_position(0, 0, 0, 10, 0) == 12


def test_clock_right_is_three():
    assert clock_position(0, 0, 10, 0, 0) == 3


def test_clock_behind_is_six():
    assert clock_position(0, 0, 0, -10, 0) == 6


def test_clock_left_is_nine():
    assert clock_position(0, 0, -10, 0, 0) == 9


def test_clock_is_relative_to_facing():
    # Same target, facing away: behind (6) instead of ahead (12).
    assert clock_position(0, 0, 0, 10, 180) == 6


def test_clock_diagonal_front_right_is_between_one_and_three():
    assert clock_position(0, 0, 10, 10, 0) in (1, 2)


def test_clock_rounds_to_the_nearest_hour():
    assert clock_position(0, 0, 10, 0, 90) == 12  # dead ahead of east-facing
