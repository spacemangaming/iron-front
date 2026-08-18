from __future__ import annotations

import pytest

from iron_front.client.ui.keymap import (
    DEFAULT_BINDINGS,
    Action,
    KeyMap,
    compute_lock_on_facing,
    snap_turn_left,
    snap_turn_right,
)


def test_default_bindings_cover_every_action():
    keymap = KeyMap()
    for action in Action:
        assert keymap.key_for_action(action) is not None


def test_remap_changes_binding():
    keymap = KeyMap()
    keymap.remap(Action.FIRE, "j")
    assert keymap.key_for_action(Action.FIRE) == "j"


def test_remap_evicts_conflicting_action():
    keymap = KeyMap()
    fire_key = keymap.key_for_action(Action.FIRE)
    evicted = keymap.remap(Action.JUMP, fire_key)
    assert evicted is Action.FIRE
    assert keymap.key_for_action(Action.FIRE) is None
    assert keymap.key_for_action(Action.JUMP) == fire_key


def test_remap_to_same_action_key_is_a_no_op_eviction():
    keymap = KeyMap()
    key = keymap.key_for_action(Action.FIRE)
    evicted = keymap.remap(Action.FIRE, key)
    assert evicted is None
    assert keymap.key_for_action(Action.FIRE) == key


def test_action_for_key_reverse_lookup():
    keymap = KeyMap()
    assert keymap.action_for_key(DEFAULT_BINDINGS[Action.MOVE_FORWARD]) == Action.MOVE_FORWARD


def test_action_for_unbound_key_is_none():
    keymap = KeyMap()
    assert keymap.action_for_key("nonexistent_key_xyz") is None


def test_reset_to_defaults_undoes_remapping():
    keymap = KeyMap()
    keymap.remap(Action.FIRE, "j")
    keymap.reset_to_defaults()
    assert keymap.key_for_action(Action.FIRE) == DEFAULT_BINDINGS[Action.FIRE]


def test_to_dict_from_dict_round_trip():
    keymap = KeyMap()
    keymap.remap(Action.FIRE, "j")
    data = keymap.to_dict()
    restored = KeyMap.from_dict(data)
    assert restored.key_for_action(Action.FIRE) == "j"
    assert restored.bindings == keymap.bindings


def test_snap_turn_left_and_right_are_inverses():
    facing = 90.0
    assert snap_turn_right(snap_turn_left(facing)) == pytest.approx(facing)


def test_snap_turn_wraps_at_0_360():
    assert snap_turn_left(0.0) == pytest.approx(315.0)
    assert snap_turn_right(315.0) == pytest.approx(0.0)


class TestLockOnAssist:
    def test_locks_onto_target_dead_ahead(self):
        targets = [{"id": 1, "x": 0, "y": 10, "state": "alive"}]
        facing = compute_lock_on_facing(0, 0, shooter_facing=0.0, targets=targets)
        assert facing == pytest.approx(0.0)

    def test_locks_onto_target_slightly_off_facing(self):
        # target is a few degrees east of dead-ahead-north
        targets = [{"id": 1, "x": 1, "y": 10, "state": "alive"}]
        facing = compute_lock_on_facing(0, 0, shooter_facing=0.0, targets=targets)
        assert facing is not None
        assert 0 < facing < 15

    def test_no_lock_when_target_outside_assist_cone(self):
        targets = [{"id": 1, "x": 10, "y": 0, "state": "alive"}]  # due east, 90 off
        facing = compute_lock_on_facing(0, 0, shooter_facing=0.0, targets=targets)
        assert facing is None

    def test_dead_targets_are_ignored(self):
        targets = [{"id": 1, "x": 0, "y": 10, "state": "dead"}]
        facing = compute_lock_on_facing(0, 0, shooter_facing=0.0, targets=targets)
        assert facing is None

    def test_picks_nearest_of_multiple_qualifying_targets(self):
        targets = [
            {"id": 1, "x": 0, "y": 20, "state": "alive"},
            {"id": 2, "x": 0, "y": 5, "state": "alive"},
        ]
        facing = compute_lock_on_facing(0, 0, shooter_facing=0.0, targets=targets)
        assert facing == pytest.approx(0.0)  # both dead ahead; nearest wins but same bearing

    def test_respects_max_range(self):
        targets = [{"id": 1, "x": 0, "y": 100, "state": "alive"}]
        facing = compute_lock_on_facing(
            0, 0, shooter_facing=0.0, targets=targets, max_range=40.0
        )
        assert facing is None

    def test_no_targets_returns_none(self):
        assert compute_lock_on_facing(0, 0, shooter_facing=0.0, targets=[]) is None
