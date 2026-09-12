"""Translates key state into Intents each frame (Phase 1.10).

Pure and framework-agnostic -- wx (Phase 1.9) supplies the actual
key-down/key-up events and held-key set; this just maps them to game
intents. Movement is polled continuously (held-key state, so holding the
forward key keeps walking; holding Shift alongside it sprints). Turning
is a discrete compass-snap press (Q/E), not continuous. Fire/jump are
also discrete press events since server-side cooldown/ammo already gates
repeat rate -- auto-fire-while-held for `auto: true` weapons is a
follow-up, not wired in yet.
"""
from __future__ import annotations

from typing import Any

from iron_front.client.ui.keymap import Action, KeyMap
from iron_front.common.protocol import Intent
from iron_front.common.rotation import move as rotate_move
from iron_front.common.rotation import snap_compass_left, snap_compass_right
from iron_front.common.tuning import SPRINT_SPEED_MULTIPLIER

SPRINT_KEY = "shift"
"""Held-modifier, checked directly rather than through KeyMap -- it's an
OS modifier key, not an independently remappable game action."""

MOVE_STEP_SIZE = 0.3
"""World units per move intent. common.rotation.move() returns a unit
(1.0) vector; sent at MOVE_SEND_HZ (20/s in session.py), an unscaled step
size covered ~72 km/h -- absurd for a walking pace on a ~1 unit = 1 metre
map (IMPLEMENTATION_PLAN.md's convention). Went 0.1 -> 0.15 -> 0.3 (~2 ->
~3 -> ~6 m/s) after live feedback that even ~3 m/s still read as "slow"
without sprint held (2026-08-23) -- the base pace is meant to be a jog,
not a walk. Sprint (1.8x, common/tuning.py) is ~10.8 m/s, a fast run."""

# Discrete (press, not hold) actions this module knows how to turn
# directly into a server Intent with no extra data needed.
_PRESS_INTENT_KINDS: dict[Action, str] = {
    Action.FIRE: "fire",
    Action.JUMP: "jump",
    Action.RELOAD: "reload",
    Action.INTERACT: "interact",
}


def move_intent_for_held_keys(
    held_keys: set[str], keymap: KeyMap, facing: float
) -> Intent | None:
    """One frame's worth of move intent from the currently-held key set.
    Movement is facing-relative: forward/back/strafe compose into a
    single move vector via common.rotation.move at 0/90/180/270 offsets
    from current facing, so "forward" always means forward regardless of
    which way the player is looking. Holding the sprint modifier scales
    the step by common.tuning.SPRINT_SPEED_MULTIPLIER.

    On foot the climb/descend keys do nothing (a pure-vertical dz with no
    horizontal component is ignored like any other zero move, and the
    server's walking sim has no vertical intent to apply). Piloting an
    air vehicle (Phase 2.5), they ride along in the same intent as `dz`
    -- one poller, one wire format; the server routes dz to the vehicle's
    climb_rate only from the driver's seat."""
    dx = dy = 0.0
    for action, turn_offset in (
        (Action.MOVE_FORWARD, 0),
        (Action.MOVE_BACKWARD, 180),
        (Action.STRAFE_RIGHT, 90),
        (Action.STRAFE_LEFT, 270),
    ):
        key = keymap.key_for_action(action)
        if key is not None and key in held_keys:
            step = rotate_move(0.0, 0.0, 0.0, facing, turn_offset)
            dx += step.x
            dy += step.y

    dz = 0
    if _held(keymap, Action.CLIMB, held_keys):
        dz += 1
    if _held(keymap, Action.DESCEND, held_keys):
        dz -= 1

    # opposing keys (e.g. forward+backward) should fully cancel, but
    # sin/cos of exactly-opposite angles leaves floating-point noise
    # (~1e-16) rather than an exact zero -- an epsilon avoids emitting a
    # spurious near-zero move intent every frame both are held.
    if abs(dx) <= 1e-9 and abs(dy) <= 1e-9 and dz == 0:
        return None

    dx *= MOVE_STEP_SIZE
    dy *= MOVE_STEP_SIZE

    sprinting = SPRINT_KEY in held_keys
    if sprinting:
        dx *= SPRINT_SPEED_MULTIPLIER
        dy *= SPRINT_SPEED_MULTIPLIER

    data: dict[str, Any] = {"dx": dx, "dy": dy, "sprint": sprinting}
    if dz != 0:
        data["dz"] = float(dz)
    return Intent(kind="move", data=data)


def _held(keymap: KeyMap, action: Action, held_keys: set[str]) -> bool:
    key = keymap.key_for_action(action)
    return key is not None and key in held_keys


def intent_for_key_press(key: str, keymap: KeyMap, facing: float = 0.0) -> Intent | None:
    """A discrete key-down event -> a server Intent. Turning (Q/E) snaps
    to the nearest compass notch in that direction from current facing,
    not a fixed offset -- see common.rotation.snap_compass_left/right.
    Returns None for keys bound to other actions (movement is handled by
    the held-key poller above; where-am-i/radar-probe/chat/etc. are
    client-local UI actions the caller handles separately, not server
    intents -- several aren't implemented yet, see keymap.Action)."""
    action = keymap.action_for_key(key)
    if action is None:
        return None
    if action is Action.TURN_LEFT:
        return Intent(kind="turn", data={"facing": snap_compass_left(facing)})
    if action is Action.TURN_RIGHT:
        return Intent(kind="turn", data={"facing": snap_compass_right(facing)})
    kind = _PRESS_INTENT_KINDS.get(action)
    if kind is None:
        return None
    return Intent(kind=kind)
