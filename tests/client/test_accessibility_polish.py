"""Phase 8 polish: the F12 audio-verbosity menu (per-category FMOD
bus volumes, persisted) and the optional visual HUD's pure geometry.
Both must be usable without sight: the menu speaks every change; the
HUD is an extra, not a dependency."""
from __future__ import annotations

import pygame
import pytest

from iron_front.common.audio_settings import VOLUME_STEP, AudioVerbosity

os_environ = pytest.importorskip("os")  # keep module import-time cheap


def test_audio_verbosity_adjust_clamps_and_persists(tmp_path):
    settings = AudioVerbosity()
    assert settings.volume_for("combat") == 1.0
    # walk down past zero: clamps
    for _ in range(15):
        settings.adjust("combat", -VOLUME_STEP)
    assert settings.volume_for("combat") == 0.0
    settings.adjust("combat", VOLUME_STEP)
    assert settings.volume_for("combat") == pytest.approx(0.1)

    path = tmp_path / "audio.json"
    settings.save(path)
    loaded = AudioVerbosity.load(path)
    assert loaded.volume_for("combat") == pytest.approx(0.1)
    assert AudioVerbosity.load(tmp_path / "absent.json").volume_for("combat") == 1.0


def test_audio_verbosity_toggle_mute_roundtrip():
    settings = AudioVerbosity()
    assert settings.toggle_mute("ui") == 0.0
    assert settings.volume_for("ui") == 0.0
    assert settings.toggle_mute("ui") == 1.0


def test_f12_menu_changes_buses_and_saves(tmp_path):
    from tests.client.test_onboarding import _key_for_name, _session

    session = _session(tmp_path)
    session._audio_settings_path = tmp_path / "audio.json"
    session.handle_keydown(_key_for_name("f12"))
    assert session.chat_mode.value == "audio_settings"
    spoken_open = session.speech.output.call_args_list[-1][0][0]
    assert "Audio settings" in spoken_open and "movement" in spoken_open

    # one left press: movement 100 -> 90, applied to the bus
    session.handle_keydown(_key_for_name("left"))
    spoken = session.speech.output.call_args_list[-1][0][0]
    assert "90 percent" in spoken
    # right again restores 100
    session.handle_keydown(_key_for_name("right"))
    spoken = session.speech.output.call_args_list[-1][0][0]
    assert "100 percent" in spoken
    session.handle_keydown(_key_for_name("left"))

    # enter mutes the current category
    session.handle_keydown(_key_for_name("return"))
    spoken = session.speech.output.call_args_list[-1][0][0]
    assert "muted" in spoken

    # escape saves and closes
    session.handle_keydown(_key_for_name("escape"))
    assert session.chat_mode.value == "none"
    from iron_front.common.audio_settings import AudioVerbosity

    saved = AudioVerbosity.load(session._audio_settings_path)
    assert saved.volume_for("movement") == 0.0


def test_visual_hud_geometry_is_pure():
    from iron_front.client.ui.visual_hud import compute_markers, facing_endpoint, world_to_screen

    # y is inverted: world north is screen up
    sx, sy = world_to_screen(0.0, 100.0, 100.0, 100.0, 200, 200)
    assert (sx, sy) == (0, 0)
    sx, sy = world_to_screen(50.0, 50.0, 100.0, 100.0, 200, 200)
    assert (sx, sy) == (100, 100)
    # facing 0 (north) ticks upward from the marker
    ex, ey = facing_endpoint(100, 100, 0.0)
    assert (ex, ey) == (100, 86)
    # markers: self last (with hp), enemies named, dead vehicles skipped
    markers = compute_markers(
        {"id": 1, "x": 5, "y": 5, "hp": 80.0, "facing": 90.0},
        {1: {"id": 1, "x": 5, "y": 5, "hp": 80.0}, 2: {"id": 2, "x": 60, "y": 60, "hp": 40.0, "username": "carol"}},
        {9: {"id": 9, "x": 30, "y": 30, "destroyed": True}, 10: {"id": 10, "x": 70, "y": 70}},
        100.0,
        100.0,
        200,
        200,
    )
    labels = [m.label for m in markers]
    assert any("carol" in label and "40" in label for label in labels)
    assert any("you" in label and "80" in label for label in labels)
    assert len([m for m in markers if m.color == (80, 140, 240)]) == 1  # only the live vehicle
    assert markers[-1].color == (240, 240, 240)  # self drawn last


def test_visual_hud_draws_headless(monkeypatch):
    pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    from iron_front.client.ui.visual_hud import VisualHud

    hud = VisualHud(100.0, 100.0, size=(120, 120))
    hud.draw(
        {"id": 1, "x": 10, "y": 10, "hp": 100.0, "facing": 45.0},
        {1: {"id": 1, "x": 10, "y": 10, "hp": 100.0}, 2: {"id": 2, "x": 60, "y": 60, "hp": 50.0, "username": "bob"}},
        {},
    )
    pygame.quit()
