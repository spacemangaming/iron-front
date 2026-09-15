from __future__ import annotations

import pytest

from iron_front.client.ui.input_loop import (
    MOVE_STEP_SIZE,
    intent_for_key_press,
    move_intent_for_held_keys,
)
from iron_front.client.ui.keymap import Action, KeyMap
from iron_front.common import rotation
from iron_front.common.tuning import SPRINT_SPEED_MULTIPLIER


@pytest.fixture
def keymap():
    return KeyMap()


def test_no_keys_held_produces_no_intent(keymap):
    assert move_intent_for_held_keys(set(), keymap, facing=0.0) is None


def test_forward_key_moves_in_facing_direction(keymap):
    intent = move_intent_for_held_keys({"up"}, keymap, facing=rotation.EAST)
    assert intent.kind == "move"
    assert intent.data["dx"] == pytest.approx(MOVE_STEP_SIZE)
    assert intent.data["dy"] == pytest.approx(0.0, abs=1e-9)
    assert intent.data["sprint"] is False


def test_backward_key_moves_opposite_facing(keymap):
    intent = move_intent_for_held_keys({"down"}, keymap, facing=rotation.NORTH)
    assert intent.data["dy"] == pytest.approx(-MOVE_STEP_SIZE)


def test_strafe_right_is_perpendicular_to_facing(keymap):
    intent = move_intent_for_held_keys({"right"}, keymap, facing=rotation.NORTH)
    assert intent.data["dx"] == pytest.approx(MOVE_STEP_SIZE)
    assert intent.data["dy"] == pytest.approx(0.0, abs=1e-9)


def test_forward_and_strafe_combine_into_one_move_intent(keymap):
    intent = move_intent_for_held_keys({"up", "right"}, keymap, facing=rotation.NORTH)
    assert intent.data["dx"] == pytest.approx(MOVE_STEP_SIZE)
    assert intent.data["dy"] == pytest.approx(MOVE_STEP_SIZE)


def test_opposite_keys_cancel_out(keymap):
    intent = move_intent_for_held_keys({"up", "down"}, keymap, facing=rotation.NORTH)
    assert intent is None  # dx=dy=0, no intent emitted


def test_respects_remapped_keys(keymap):
    keymap.remap(Action.MOVE_FORWARD, "w")
    assert move_intent_for_held_keys({"up"}, keymap, facing=0.0) is None  # old key, now unbound
    intent = move_intent_for_held_keys({"w"}, keymap, facing=0.0)
    assert intent is not None


class TestSprint:
    def test_holding_shift_scales_and_flags_the_move(self, keymap):
        plain = move_intent_for_held_keys({"up"}, keymap, facing=rotation.NORTH)
        sprinting = move_intent_for_held_keys({"up", "shift"}, keymap, facing=rotation.NORTH)
        assert sprinting.data["sprint"] is True
        assert sprinting.data["dy"] == pytest.approx(plain.data["dy"] * SPRINT_SPEED_MULTIPLIER)

    def test_shift_alone_produces_no_intent(self, keymap):
        assert move_intent_for_held_keys({"shift"}, keymap, facing=0.0) is None


class TestCompassSnapTurn:
    def test_turn_left_key_press_snaps_left(self, keymap):
        intent = intent_for_key_press("q", keymap, facing=100.0)
        assert intent.kind == "turn"
        assert intent.data["facing"] == pytest.approx(90.0)

    def test_turn_right_key_press_snaps_right(self, keymap):
        intent = intent_for_key_press("e", keymap, facing=100.0)
        assert intent.kind == "turn"
        assert intent.data["facing"] == pytest.approx(135.0)

    def test_turning_is_not_polled_while_held(self, keymap):
        # unlike the old continuous-turn scheme, Q/E do nothing in the
        # held-key move poller -- they're discrete presses only
        intent = move_intent_for_held_keys({"q"}, keymap, facing=0.0)
        assert intent is None


def test_fire_key_press_produces_fire_intent(keymap):
    intent = intent_for_key_press(keymap.key_for_action(Action.FIRE), keymap)
    assert intent is not None
    assert intent.kind == "fire"


def test_jump_key_press_produces_jump_intent(keymap):
    intent = intent_for_key_press(keymap.key_for_action(Action.JUMP), keymap)
    assert intent.kind == "jump"


def test_where_am_i_key_press_produces_no_server_intent(keymap):
    # client-local action, not a server intent -- caller handles it separately
    intent = intent_for_key_press(keymap.key_for_action(Action.WHERE_AM_I), keymap)
    assert intent is None


def test_chat_key_press_produces_no_intent_yet(keymap):
    # reserved binding, server-side chat isn't implemented yet
    intent = intent_for_key_press(keymap.key_for_action(Action.CHAT_GLOBAL), keymap)
    assert intent is None


def test_unbound_key_press_produces_no_intent(keymap):
    assert intent_for_key_press("totally_unbound_key", keymap) is None


# --- climb/descend (Phase 2.5) ----------------------------------------------


def test_climb_held_rides_the_move_intent_as_dz():
    keymap = KeyMap()
    intent = move_intent_for_held_keys({"pageup"}, keymap, facing=0.0)
    assert intent is not None
    assert intent.data["dz"] == 1.0
    assert intent.data["dx"] == 0.0  # pure vertical: hover-climb


def test_descend_held_sends_negative_dz():
    keymap = KeyMap()
    intent = move_intent_for_held_keys({"pagedown"}, keymap, facing=0.0)
    assert intent is not None
    assert intent.data["dz"] == -1.0


def test_climb_and_descend_held_together_cancel():
    keymap = KeyMap()
    intent = move_intent_for_held_keys({"pageup", "pagedown"}, keymap, facing=0.0)
    assert intent is None  # dz 0, no horizontal input: nothing to send


def test_no_climb_keys_means_no_dz_on_the_wire():
    keymap = KeyMap()
    intent = move_intent_for_held_keys({"up"}, keymap, facing=0.0)
    assert "dz" not in intent.data  # walking clients keep the old payload


def test_rebound_climb_key_is_honored():
    keymap = KeyMap()
    keymap.remap(Action.CLIMB, "home")
    intent = move_intent_for_held_keys({"home"}, keymap, facing=0.0)
    assert intent is not None and intent.data["dz"] == 1.0
