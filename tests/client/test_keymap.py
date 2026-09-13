from __future__ import annotations

import pytest

from iron_front.client.ui.keymap import (
    DEFAULT_BINDINGS,
    Action,
    KeyMap,
    compute_lock_on_facing,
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


# --- climb/descend defaults (Phase 2.5) --------------------------------------


def test_climb_and_descend_default_to_page_up_and_page_down():
    assert DEFAULT_BINDINGS[Action.CLIMB] == "pageup"
    assert DEFAULT_BINDINGS[Action.DESCEND] == "pagedown"


def test_climb_keys_remap_like_any_other_action():
    keymap = KeyMap()
    displaced = keymap.remap(Action.CLIMB, "home")
    assert displaced is None
    assert keymap.key_for_action(Action.CLIMB) == "home"


# --- stats / leaderboard hotkeys (Phase 4.1) ---------------------------------


def test_stats_and_leaderboard_default_to_f7_and_f8():
    assert DEFAULT_BINDINGS[Action.MY_STATS] == "f7"
    assert DEFAULT_BINDINGS[Action.LEADERBOARD] == "f8"


def test_f7_is_free_before_stats_claimed_it():
    # The F1-F6 set existed first; F7/F8 must not have stolen any.
    assert DEFAULT_BINDINGS[Action.ONLINE_PLAYERS] == "f1"
    assert DEFAULT_BINDINGS[Action.SERVER_UPTIME] == "f2"
    assert DEFAULT_BINDINGS[Action.PING] == "f3"
    assert DEFAULT_BINDINGS[Action.WHERE_AM_I] == "f4"
    assert DEFAULT_BINDINGS[Action.CHANNEL_SELECT] == "f5"
    assert DEFAULT_BINDINGS[Action.RADAR_PROBE] == "f6"


# --- squad keys (Phase 4.3) ---------------------------------------------------


def test_squad_defaults():
    assert DEFAULT_BINDINGS[Action.SQUAD_CHAT] == "k"
    assert DEFAULT_BINDINGS[Action.SQUAD_STATUS] == "j"
    assert DEFAULT_BINDINGS[Action.SQUAD_ACCEPT] == "y"
    assert DEFAULT_BINDINGS[Action.SQUAD_DECLINE] == "n"


# --- loadout + inventory keys (Phase 4.2) -------------------------------------


def test_loadout_and_inventory_defaults():
    assert DEFAULT_BINDINGS[Action.LOADOUT_SELECT] == "l"
    assert DEFAULT_BINDINGS[Action.INVENTORY] == "i"


def test_l_and_i_were_free_before_4_2_claimed_them():
    # No other action may have lost its key to make room.
    owners = {key: action for action, key in DEFAULT_BINDINGS.items()}
    assert owners["l"] == Action.LOADOUT_SELECT
    assert owners["i"] == Action.INVENTORY
    assert len(owners) == len(DEFAULT_BINDINGS)  # no two actions share a key


# --- skill tree key (Phase 4.4) ------------------------------------------------


def test_skills_defaults_to_z():
    assert DEFAULT_BINDINGS[Action.SKILLS] == "z"
    owners = {key: action for action, key in DEFAULT_BINDINGS.items()}
    assert owners["z"] == Action.SKILLS


def test_chat_settings_default_to_f9():
    assert DEFAULT_BINDINGS[Action.CHAT_SETTINGS] == "f9"
