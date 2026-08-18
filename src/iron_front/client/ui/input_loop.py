"""Translates key state into Intents each frame (Phase 1.10).

Pure and framework-agnostic -- wx (Phase 1.9) supplies the actual
key-down/key-up events and held-key set; this just maps them to game
intents. Movement/turning are polled continuously (held-key state, so
holding W keeps walking); fire/jump are discrete press events (one
Intent per key-down, not per frame) since server-side cooldown/ammo
already gates repeat rate -- auto-fire-while-held for `auto: true`
weapons is a follow-up, not wired in yet.
"""
from __future__ import annotations

from iron_front.client.ui.keymap import Action, KeyMap, snap_turn_left, snap_turn_right
from iron_front.common.protocol import Intent
from iron_front.common.rotation import move as rotate_move

# Discrete (press, not hold) actions this module knows how to turn
# directly into a server Intent with no extra data needed.
_PRESS_INTENT_KINDS: dict[Action, str] = {
    Action.FIRE: "fire",
    Action.JUMP: "jump",
}


def move_turn_intents_for_held_keys(
    held_keys: set[str], keymap: KeyMap, facing: float
) -> list[Intent]:
    """One frame's worth of move/turn intents from the currently-held key
    set. Movement is facing-relative: forward/back/strafe compose into a
    single move vector via common.rotation.move at 0/90/180/270 offsets
    from current facing, so "forward" always means forward regardless of
    which way the player is looking."""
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

    intents: list[Intent] = []
    # opposing keys (e.g. forward+backward) should fully cancel, but
    # sin/cos of exactly-opposite angles leaves floating-point noise
    # (~1e-16) rather than an exact zero -- an epsilon avoids emitting a
    # spurious near-zero move intent every frame both are held.
    if abs(dx) > 1e-9 or abs(dy) > 1e-9:
        intents.append(Intent(kind="move", data={"dx": dx, "dy": dy}))

    turn_left_key = keymap.key_for_action(Action.TURN_LEFT)
    turn_right_key = keymap.key_for_action(Action.TURN_RIGHT)
    if turn_left_key is not None and turn_left_key in held_keys:
        intents.append(Intent(kind="turn", data={"facing": snap_turn_left(facing)}))
    elif turn_right_key is not None and turn_right_key in held_keys:
        intents.append(Intent(kind="turn", data={"facing": snap_turn_right(facing)}))

    return intents


def intent_for_key_press(key: str, keymap: KeyMap) -> Intent | None:
    """A discrete key-down event -> a server Intent, for the actions that
    map directly to one (fire, jump). Returns None for keys bound to
    other actions (movement/turning are handled by the held-key poller
    above; where-am-i/radar-probe/menu/chat are client-local UI actions
    the caller handles separately, not server intents)."""
    action = keymap.action_for_key(key)
    if action is None:
        return None
    kind = _PRESS_INTENT_KINDS.get(action)
    if kind is None:
        return None
    return Intent(kind=kind)
