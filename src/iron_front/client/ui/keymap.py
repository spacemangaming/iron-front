"""Remappable keybindings + keyboard-only combat aiming (Phase 1.10).

README §6: all keybinds remappable, combat fully playable via keyboard
only -- no mouse-required aiming. Compass-snap turning (Q/E ->
common/rotation.snap_compass_left/right) plus a soft lock-on assist here
are what make that actually playable without a mouse.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from iron_front.common.rotation import calculate_x_y_angle, get_2d_distance


class Action(StrEnum):
    MOVE_FORWARD = "move_forward"
    MOVE_BACKWARD = "move_backward"
    STRAFE_LEFT = "strafe_left"
    STRAFE_RIGHT = "strafe_right"
    TURN_LEFT = "turn_left"  # discrete compass-snap turn, not continuous
    TURN_RIGHT = "turn_right"
    FIRE = "fire"
    RELOAD = "reload"
    JUMP = "jump"
    WHERE_AM_I = "where_am_i"
    RADAR_PROBE = "radar_probe"
    MENU = "menu"
    CHAT_GLOBAL = "chat_global"  # language-channeled, see common/chat.py
    CHAT_LOCAL = "chat_local"  # map chat, proximity-scoped (~100m)
    # No CHAT_PRIVATE action -- private messages are /pm and /r commands
    # typed inside the CHAT_GLOBAL box, not a separate keybinding.
    CHANNEL_SELECT = "channel_select"  # pick which language channel chat_global uses
    CHAT_SETTINGS = "chat_settings"  # per-channel verbosity toggles (Phase 4.6)
    ONLINE_PLAYERS = "online_players"
    SERVER_UPTIME = "server_uptime"
    MY_STATS = "my_stats"  # kills/deaths/XP/rank readout (Phase 4.1)
    LEADERBOARD = "leaderboard"  # top players by kills (Phase 4.1)
    SQUAD_CHAT = "squad_chat"  # compose to squad members only (Phase 4.3)
    SQUAD_STATUS = "squad_status"  # speak squad roster with clock positions (Phase 4.3)
    SQUAD_ACCEPT = "squad_accept"  # accept a pending squad invite (Phase 4.3)
    SQUAD_DECLINE = "squad_decline"  # decline a pending squad invite (Phase 4.3)
    LOADOUT_SELECT = "loadout_select"  # browse/apply a loadout preset (Phase 4.2)
    INVENTORY = "inventory"  # speak carried throwables/deployables (Phase 4.2)
    SKILLS = "skills"  # browse/buy/activate skill-tree entries (Phase 4.4)
    ATTACHMENTS = "attachments"  # browse/buy attachments for the current weapon (Phase 4.5)
    PING = "ping"
    WEAPON_SELECT = "weapon_select"  # browse/equip from the content roster (Phase 2.3)
    THROW = "throw"  # alt-fire for weapons with `thrown` stats (e.g. a thrown knife)
    INTERACT = "interact"  # use whatever is in reach (e.g. a resupply crate)
    ENTER_VEHICLE = "enter_vehicle"  # board a nearby vehicle, or exit the one you're in (Phase 2.4)
    SWITCH_SEAT = "switch_seat"  # dev-only: cycle seats in the vehicle you're already in, gated by IS_DEV_BUILD in session.py
    CLIMB = "climb"  # held: pilot input, gain altitude (air vehicles, Phase 2.5)
    DESCEND = "descend"  # held: pilot input, lose altitude / land (air vehicles, Phase 2.5)
    TUTORIAL = "tutorial"  # replay/restart the onboarding coach (Phase 8)
    REMAP = "remap"  # open the spoken key-remap browser (Phase 8)
    AUDIO_SETTINGS = "audio_settings"  # per-category FMOD bus volumes (Phase 8)


DEFAULT_BINDINGS: dict[Action, str] = {
    Action.MOVE_FORWARD: "up",
    Action.MOVE_BACKWARD: "down",
    Action.STRAFE_LEFT: "left",
    Action.STRAFE_RIGHT: "right",
    Action.TURN_LEFT: "q",
    Action.TURN_RIGHT: "e",
    Action.FIRE: "control",
    Action.RELOAD: "r",
    Action.JUMP: "space",
    Action.WHERE_AM_I: "f4",
    Action.CHANNEL_SELECT: "f5",
    Action.CHAT_SETTINGS: "f9",
    Action.RADAR_PROBE: "f6",
    Action.MENU: "escape",
    Action.CHAT_GLOBAL: "/",
    Action.CHAT_LOCAL: "\\",
    Action.ONLINE_PLAYERS: "f1",
    Action.SERVER_UPTIME: "f2",
    Action.MY_STATS: "f7",
    Action.LEADERBOARD: "f8",
    Action.SQUAD_CHAT: "k",
    Action.SQUAD_STATUS: "j",
    Action.SQUAD_ACCEPT: "y",
    Action.SQUAD_DECLINE: "n",
    Action.LOADOUT_SELECT: "l",
    Action.INVENTORY: "i",
    Action.SKILLS: "z",
    Action.ATTACHMENTS: "o",
    Action.PING: "f3",
    Action.WEAPON_SELECT: "v",
    Action.THROW: "g",
    Action.INTERACT: "f",
    Action.ENTER_VEHICLE: "b",
    Action.SWITCH_SEAT: "m",  # dev-only; "n" went to squad-decline in Phase 4.3
    Action.CLIMB: "pageup",
    Action.DESCEND: "pagedown",
    Action.TUTORIAL: "f10",
    Action.REMAP: "f11",
    Action.AUDIO_SETTINGS: "f12",
}

LOCK_ON_ASSIST_CONE_DEGREES = 15.0
"""Wider than any weapon's actual firing spread (README §7's roster is
narrower than this) -- the point is forgiving pre-aim, not free damage."""


@dataclass
class KeyMap:
    bindings: dict[Action, str] = field(default_factory=lambda: dict(DEFAULT_BINDINGS))

    def remap(self, action: Action, key: str) -> Action | None:
        """Bind `key` to `action`. If another action already owned that
        key, it's unbound (returned) -- two actions can't share one key in
        a keyboard-only scheme with no modifiers."""
        previous_owner = self.action_for_key(key)
        if previous_owner is not None and previous_owner is not action:
            del self.bindings[previous_owner]
        self.bindings[action] = key
        return previous_owner if previous_owner is not action else None

    def action_for_key(self, key: str) -> Action | None:
        for action, bound_key in self.bindings.items():
            if bound_key == key:
                return action
        return None

    def key_for_action(self, action: Action) -> str | None:
        return self.bindings.get(action)

    def reset_to_defaults(self) -> None:
        self.bindings = dict(DEFAULT_BINDINGS)

    def save(self, path: Path | None) -> None:
        """Best-effort persistence, same contract as ChatVerbosity: an
        unwritable settings file is silently non-persistent, never
        fatal -- the game must not refuse to start over keybindings."""
        if path is None:
            return
        try:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.to_dict()), encoding="utf-8")
        except OSError:
            pass

    @classmethod
    def load(cls, path: Path | None) -> KeyMap:
        if path is None:
            return cls()
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return cls.from_dict(data)
        except (OSError, ValueError, TypeError):
            return cls()

    def to_dict(self) -> dict[str, str]:
        return {action.value: key for action, key in self.bindings.items()}

    @classmethod
    def from_dict(cls, data: dict[str, str]) -> KeyMap:
        keymap = cls(bindings={})
        for action_value, key in data.items():
            keymap.bindings[Action(action_value)] = key
        return keymap


def compute_lock_on_facing(
    shooter_x: float,
    shooter_y: float,
    shooter_facing: float,
    targets: list[dict],
    assist_cone: float = LOCK_ON_ASSIST_CONE_DEGREES,
    max_range: float | None = None,
) -> float | None:
    """Nearest alive target within `assist_cone` degrees of current
    facing, as an absolute facing angle to snap onto -- or None if nothing
    qualifies (caller keeps their own facing). Client-side aim assist
    only; the server's hitscan resolution is authoritative regardless."""
    best_distance = None
    best_facing = None
    for target in targets:
        if target.get("state") not in (None, "alive"):
            continue
        distance = get_2d_distance(shooter_x, shooter_y, target["x"], target["y"])
        if max_range is not None and distance > max_range:
            continue
        bearing_offset = calculate_x_y_angle(
            shooter_x, shooter_y, target["x"], target["y"], shooter_facing
        )
        angular_offset = bearing_offset if bearing_offset <= 180 else 360 - bearing_offset
        if angular_offset > assist_cone:
            continue
        if best_distance is None or distance < best_distance:
            best_distance = distance
            best_facing = (shooter_facing + bearing_offset) % 360

    return best_facing
