"""held_key_names()/key_name_for_event() are pure translation logic --
tested against a fake pressed-object (matching pygame's indexable
ScancodeWrapper interface) rather than real SDL state, since
pygame.key.get_pressed() only reflects genuine OS input events (verified:
synthetic pygame.event.post() KEYDOWN events do NOT update it), which a
headless test box can't produce.
"""
from __future__ import annotations

import pygame
import pytest

from iron_front.client.game.pygame_keys import held_key_names, key_name_for_event


class FakePressed:
    def __init__(self, held: set[int]) -> None:
        self._held = held

    def __getitem__(self, key: int) -> bool:
        return key in self._held


@pytest.fixture(autouse=True, scope="module")
def _pygame_init():
    import os

    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    pygame.display.set_mode((10, 10))
    yield
    pygame.quit()


def test_no_keys_held():
    assert held_key_names(FakePressed(set())) == set()


def test_single_movement_key_held():
    assert held_key_names(FakePressed({pygame.K_UP})) == {"up"}


def test_multiple_keys_held():
    held = FakePressed({pygame.K_UP, pygame.K_RIGHT})
    assert held_key_names(held) == {"up", "right"}


def test_shift_variants_both_map_to_shift():
    assert held_key_names(FakePressed({pygame.K_LSHIFT})) == {"shift"}
    assert held_key_names(FakePressed({pygame.K_RSHIFT})) == {"shift"}


def test_control_variants_both_map_to_control():
    assert held_key_names(FakePressed({pygame.K_LCTRL})) == {"control"}
    assert held_key_names(FakePressed({pygame.K_RCTRL})) == {"control"}


def test_movement_and_sprint_combine():
    held = FakePressed({pygame.K_UP, pygame.K_LSHIFT})
    assert held_key_names(held) == {"up", "shift"}


def test_key_name_for_event_known_key():
    assert key_name_for_event(pygame.K_q) == "q"
    assert key_name_for_event(pygame.K_F1) == "f1"
    assert key_name_for_event(pygame.K_SLASH) == "/"


def test_key_name_for_event_modifier_key():
    assert key_name_for_event(pygame.K_LSHIFT) == "shift"
    assert key_name_for_event(pygame.K_RCTRL) == "control"


def test_key_name_for_event_unbound_key_is_none():
    # Phase 8 remapping brought the ordinary letters/punctuation into the
    # vocabulary (unbound names are inert), so "unmapped" now means keys
    # no real binding would ever want.
    assert key_name_for_event(pygame.K_F13) is None


def test_all_default_bindings_have_a_pygame_mapping():
    """Every key in keymap.DEFAULT_BINDINGS should be reachable from some
    pygame key constant -- catches a rebind that forgot to update the
    translation table."""
    from iron_front.client.game.pygame_keys import PYGAME_KEY_TO_NAME, PYGAME_MODIFIER_KEY_TO_NAME
    from iron_front.client.ui.keymap import DEFAULT_BINDINGS

    mapped_names = set(PYGAME_KEY_TO_NAME.values()) | set(PYGAME_MODIFIER_KEY_TO_NAME.values())
    for action, key in DEFAULT_BINDINGS.items():
        assert key in mapped_names, f"{action} is bound to {key!r}, which no pygame key maps to"


def test_page_up_and_page_down_map_to_climb_key_names():
    assert key_name_for_event(pygame.K_PAGEUP) == "pageup"
    assert key_name_for_event(pygame.K_PAGEDOWN) == "pagedown"
    held = held_key_names(FakePressed({pygame.K_PAGEUP}))
    assert "pageup" in held


def test_f7_and_f8_map_to_stats_and_leaderboard_names():
    assert key_name_for_event(pygame.K_F7) == "f7"
    assert key_name_for_event(pygame.K_F8) == "f8"


def test_squad_keys_map():
    assert key_name_for_event(pygame.K_k) == "k"
    assert key_name_for_event(pygame.K_j) == "j"
    assert key_name_for_event(pygame.K_y) == "y"


def test_loadout_and_inventory_keys_map():
    assert key_name_for_event(pygame.K_l) == "l"
    assert key_name_for_event(pygame.K_i) == "i"


def test_skill_menu_key_maps():
    assert key_name_for_event(pygame.K_z) == "z"


def test_f9_maps():
    assert key_name_for_event(pygame.K_F9) == "f9"
