"""Maps pygame key constants to the string key identifiers used by
client/ui/keymap.py's KeyMap -- kept as a pure translation table, separate
from the actual pygame event loop (client/game/session.py), so it's
testable without a live pygame window.
"""
from __future__ import annotations

import pygame

PYGAME_KEY_TO_NAME: dict[int, str] = {
    pygame.K_UP: "up",
    pygame.K_DOWN: "down",
    pygame.K_LEFT: "left",
    pygame.K_RIGHT: "right",
    pygame.K_SPACE: "space",
    pygame.K_r: "r",
    pygame.K_q: "q",
    pygame.K_e: "e",
    pygame.K_v: "v",
    pygame.K_g: "g",
    pygame.K_f: "f",
    pygame.K_b: "b",
    pygame.K_n: "n",
    pygame.K_j: "j",
    pygame.K_k: "k",
    pygame.K_i: "i",
    pygame.K_z: "z",
    pygame.K_o: "o",
    pygame.K_l: "l",
    pygame.K_y: "y",
    pygame.K_m: "m",
    pygame.K_ESCAPE: "escape",
    pygame.K_SLASH: "/",
    pygame.K_BACKSLASH: "\\",
    pygame.K_F1: "f1",
    pygame.K_F2: "f2",
    pygame.K_F3: "f3",
    pygame.K_F4: "f4",
    pygame.K_F5: "f5",
    pygame.K_F6: "f6",
    pygame.K_F7: "f7",
    pygame.K_F8: "f8",
    pygame.K_F9: "f9",
    pygame.K_F10: "f10",
    pygame.K_F11: "f11",
    pygame.K_F12: "f12",
    pygame.K_PAGEUP: "pageup",
    pygame.K_PAGEDOWN: "pagedown",
    # The remaining letters and common punctuation: remapping (Phase 8)
    # must be able to offer real choices, and an unbound name here is
    # inert until an Action binds it.
    pygame.K_a: "a",
    pygame.K_c: "c",
    pygame.K_d: "d",
    pygame.K_h: "h",
    pygame.K_p: "p",
    pygame.K_s: "s",
    pygame.K_t: "t",
    pygame.K_u: "u",
    pygame.K_w: "w",
    pygame.K_x: "x",
    pygame.K_COMMA: "comma",
    pygame.K_PERIOD: "period",
    pygame.K_SEMICOLON: "semicolon",
}

# Left/right variants of modifier keys both map to the same logical name --
# KeyMap doesn't distinguish which physical Shift/Control was pressed.
PYGAME_MODIFIER_KEY_TO_NAME: dict[int, str] = {
    pygame.K_LSHIFT: "shift",
    pygame.K_RSHIFT: "shift",
    pygame.K_LCTRL: "control",
    pygame.K_RCTRL: "control",
}


def held_key_names(pressed: pygame.key.ScancodeWrapper) -> set[str]:
    """Build the held-key-name set client/ui/input_loop.py expects, from
    pygame.key.get_pressed()'s per-frame snapshot."""
    names: set[str] = set()
    for pg_key, name in PYGAME_KEY_TO_NAME.items():
        if pressed[pg_key]:
            names.add(name)
    for pg_key, name in PYGAME_MODIFIER_KEY_TO_NAME.items():
        if pressed[pg_key]:
            names.add(name)
    return names


def key_name_for_event(pg_key: int) -> str | None:
    """Translate a single pygame KEYDOWN event's key code, for discrete
    press handling. Returns None for keys with no binding in our scheme."""
    if pg_key in PYGAME_KEY_TO_NAME:
        return PYGAME_KEY_TO_NAME[pg_key]
    return PYGAME_MODIFIER_KEY_TO_NAME.get(pg_key)
