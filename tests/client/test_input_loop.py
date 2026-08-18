from __future__ import annotations

import pytest

from iron_front.client.ui.input_loop import intent_for_key_press, move_turn_intents_for_held_keys
from iron_front.client.ui.keymap import Action, KeyMap
from iron_front.common import rotation


@pytest.fixture
def keymap():
    return KeyMap()


def test_no_keys_held_produces_no_intents(keymap):
    assert move_turn_intents_for_held_keys(set(), keymap, facing=0.0) == []


def test_forward_key_moves_in_facing_direction(keymap):
    intents = move_turn_intents_for_held_keys({"w"}, keymap, facing=rotation.EAST)
    assert len(intents) == 1
    assert intents[0].kind == "move"
    assert intents[0].data["dx"] == pytest.approx(1.0)
    assert intents[0].data["dy"] == pytest.approx(0.0, abs=1e-9)


def test_backward_key_moves_opposite_facing(keymap):
    intents = move_turn_intents_for_held_keys({"s"}, keymap, facing=rotation.NORTH)
    assert intents[0].data["dy"] == pytest.approx(-1.0)


def test_strafe_right_is_perpendicular_to_facing(keymap):
    intents = move_turn_intents_for_held_keys({"d"}, keymap, facing=rotation.NORTH)
    assert intents[0].data["dx"] == pytest.approx(1.0)
    assert intents[0].data["dy"] == pytest.approx(0.0, abs=1e-9)


def test_forward_and_strafe_combine_into_one_move_intent(keymap):
    intents = move_turn_intents_for_held_keys({"w", "d"}, keymap, facing=rotation.NORTH)
    move_intents = [i for i in intents if i.kind == "move"]
    assert len(move_intents) == 1
    assert move_intents[0].data["dx"] == pytest.approx(1.0)
    assert move_intents[0].data["dy"] == pytest.approx(1.0)


def test_opposite_keys_cancel_out(keymap):
    intents = move_turn_intents_for_held_keys({"w", "s"}, keymap, facing=rotation.NORTH)
    assert [i for i in intents if i.kind == "move"] == []  # dx=dy=0, no intent emitted


def test_turn_left_key_produces_turn_intent(keymap):
    intents = move_turn_intents_for_held_keys({"left"}, keymap, facing=0.0)
    turn_intents = [i for i in intents if i.kind == "turn"]
    assert len(turn_intents) == 1
    assert turn_intents[0].data["facing"] == pytest.approx(315.0)


def test_turn_right_key_produces_turn_intent(keymap):
    intents = move_turn_intents_for_held_keys({"right"}, keymap, facing=0.0)
    turn_intents = [i for i in intents if i.kind == "turn"]
    assert turn_intents[0].data["facing"] == pytest.approx(45.0)


def test_move_and_turn_can_combine(keymap):
    intents = move_turn_intents_for_held_keys({"w", "left"}, keymap, facing=0.0)
    kinds = {i.kind for i in intents}
    assert kinds == {"move", "turn"}


def test_respects_remapped_keys(keymap):
    keymap.remap(Action.MOVE_FORWARD, "up")
    intents = move_turn_intents_for_held_keys({"w"}, keymap, facing=0.0)  # old key, now unbound
    assert [i for i in intents if i.kind == "move"] == []
    intents2 = move_turn_intents_for_held_keys({"up"}, keymap, facing=0.0)
    assert len(intents2) == 1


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


def test_unbound_key_press_produces_no_intent(keymap):
    assert intent_for_key_press("totally_unbound_key", keymap) is None
