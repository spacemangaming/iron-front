"""GameSession's message/input handling, tested via dependency injection
(fake engine/pool/speech/network) -- independent of a real pygame window,
audio device, or live server. The blocking run() loop itself isn't
exercised here (same as Server.run()); verified by hand instead.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pygame
import pytest

from iron_front.client.audio.engine import SoundCategory
from iron_front.client.game.session import GameSession
from iron_front.client.ui.keymap import KeyMap
from iron_front.common.mapformat import parse_map
from iron_front.common.protocol import Announce, StateDelta

MAP_TEXT = "mapname:t\nmaxx:60\nmaxy:60\nmaxz:10\nplatform:0:60:0:60:0:grass\nzone:0:60:0:60:0:10:the field\n"


class FakeNetwork:
    def __init__(self) -> None:
        self.submitted = []

    def submit(self, coro):
        self.submitted.append(coro)
        coro.close()  # avoid "coroutine was never awaited" warnings
        return MagicMock()


@pytest.fixture
def session():
    return GameSession(
        network=FakeNetwork(),
        reader=MagicMock(),
        writer=MagicMock(),
        entity_id=1,
        start_x=5.0,
        start_y=5.0,
        start_z=0.0,
        keymap=KeyMap(),
        speech=MagicMock(),
        map_data=parse_map(MAP_TEXT),
    )


def test_state_delta_updates_own_position_and_facing(session):
    state = StateDelta(entities=[{"id": 1, "x": 9.0, "y": 3.0, "z": 0.0, "facing": 90.0, "hp": 100.0, "state": "alive"}])
    session.process_message(state)
    assert (session.own.x, session.own.y, session.own.facing) == (9.0, 3.0, 90.0)


def test_state_delta_does_not_crash_if_own_entity_missing(session):
    state = StateDelta(entities=[{"id": 999, "x": 0, "y": 0, "z": 0, "facing": 0, "hp": 100, "state": "alive"}])
    session.process_message(state)  # own entity_id=1 not present -- should just not update
    assert session.own.x == 5.0


def test_footstep_event_plays_positioned_sound(session):
    session.engine = MagicMock()
    state = StateDelta(
        entities=[{"id": 1, "x": 5.0, "y": 5.0, "z": 0.0, "facing": 0.0, "hp": 100.0, "state": "alive"}],
        events=[{"type": "footstep", "entity_id": 1, "tiletype": "grass"}],
    )
    session.process_message(state)
    session.engine.play.assert_called_once_with(
        str(session.sounds_dir / "footstep_grass.wav"),
        SoundCategory.MOVEMENT,
        position=(5.0, 5.0, 0.0),
        loop=False,
    )


def test_footstep_for_unknown_entity_is_ignored(session):
    session.engine = MagicMock()
    state = StateDelta(entities=[], events=[{"type": "footstep", "entity_id": 42, "tiletype": "grass"}])
    session.process_message(state)
    session.engine.play.assert_not_called()


def test_footstep_playback_error_does_not_raise(session):
    session.engine = MagicMock()
    session.engine.play.side_effect = RuntimeError("fmod exploded")
    state = StateDelta(
        entities=[{"id": 1, "x": 5.0, "y": 5.0, "z": 0.0, "facing": 0.0, "hp": 100.0, "state": "alive"}],
        events=[{"type": "footstep", "entity_id": 1, "tiletype": "lava"}],
    )
    session.process_message(state)  # must not raise


def test_death_event_speaks_combat_priority(session):
    state = StateDelta(entities=[], events=[{"type": "death", "entity_id": 2, "killer_id": 1}])
    session.process_message(state)
    session.speech.output.assert_called_once()
    args, _kwargs = session.speech.output.call_args
    assert "eliminated" in args[0]


def test_own_respawn_event_speaks(session):
    state = StateDelta(entities=[], events=[{"type": "respawn", "entity_id": 1}])
    session.process_message(state)
    session.speech.output.assert_called_once()


def test_other_entity_respawn_event_is_silent(session):
    state = StateDelta(entities=[], events=[{"type": "respawn", "entity_id": 2}])
    session.process_message(state)
    session.speech.output.assert_not_called()


def test_auth_error_announce_is_spoken(session):
    session.process_message(Announce(kind="auth_error", text="something broke"))
    session.speech.output.assert_called_once()
    assert "something broke" in session.speech.output.call_args[0][0]


def test_speak_is_a_no_op_with_no_speech_engine():
    session = GameSession(
        network=FakeNetwork(), reader=MagicMock(), writer=MagicMock(), entity_id=1,
        start_x=0, start_y=0, start_z=0, keymap=KeyMap(), speech=None, map_data=parse_map(MAP_TEXT),
    )
    session._speak("hello")  # must not raise


class TestKeydownHandling:
    def test_fire_key_sends_intent(self, session):
        session.handle_keydown(pygame.K_LCTRL)
        assert len(session.network.submitted) == 1

    def test_menu_key_stops_the_session(self, session):
        session._running = True
        session.handle_keydown(pygame.K_ESCAPE)
        assert session._running is False

    def test_where_am_i_key_speaks_and_sends_no_intent(self, session):
        session.handle_keydown(pygame.K_F4)
        session.speech.output.assert_called_once()
        assert session.network.submitted == []

    def test_radar_probe_key_speaks_and_sends_no_intent(self, session):
        session.handle_keydown(pygame.K_F5)
        session.speech.output.assert_called_once()
        assert session.network.submitted == []

    def test_unbound_key_does_nothing(self, session):
        session.handle_keydown(pygame.K_z)
        assert session.network.submitted == []
        session.speech.output.assert_not_called()

    def test_turn_key_sends_turn_intent(self, session):
        session.handle_keydown(pygame.K_q)
        assert len(session.network.submitted) == 1


class _DefaultFalseDict(dict):
    def __getitem__(self, key):
        return self.get(key, False)


class TestMovementPolling:
    def test_held_forward_key_sends_move_intent(self, session):
        pressed = _DefaultFalseDict({pygame.K_UP: True})
        session.poll_and_send_movement(pressed)
        assert len(session.network.submitted) == 1

    def test_no_keys_held_sends_nothing(self, session):
        session.poll_and_send_movement(_DefaultFalseDict())
        assert session.network.submitted == []


def test_cleanup_closes_the_connection(session):
    session._cleanup()  # pygame.quit() is safe to call without init()
    assert len(session.network.submitted) == 1
