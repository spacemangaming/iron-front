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
from iron_front.common.soundmap import SoundRegistry

MAP_TEXT = "mapname:t\nmaxx:60\nmaxy:60\nmaxz:10\nplatform:0:60:0:60:0:grass\nzone:0:60:0:60:0:10:the field\n"


class FakeNetwork:
    def __init__(self) -> None:
        self.submitted = []

    def submit(self, coro):
        self.submitted.append(coro)
        coro.close()  # avoid "coroutine was never awaited" warnings
        return MagicMock()


def _single_candidate_registry(tmp_path) -> SoundRegistry:
    """A SoundRegistry with exactly one candidate per key, so
    _play_footstep/_play_gunshot resolve to a deterministic filename
    instead of a random pick among the real content's variants."""
    import json

    footsteps_path = tmp_path / "footsteps.json"
    weapons_path = tmp_path / "weapons.json"
    footsteps_path.write_text(json.dumps({"grass": ["footstep_grass.wav"]}))
    weapons_path.write_text(
        json.dumps({"grenner_p9": {"fire": ["weapon_grenner_p9_fire.wav"]}})
    )
    return SoundRegistry(footsteps_path=footsteps_path, weapons_path=weapons_path)


@pytest.fixture
def session(tmp_path):
    return GameSession(
        network=FakeNetwork(),
        reader=MagicMock(),
        writer=MagicMock(),
        channel=MagicMock(),
        entity_id=1,
        start_x=5.0,
        start_y=5.0,
        start_z=0.0,
        keymap=KeyMap(),
        speech=MagicMock(),
        map_data=parse_map(MAP_TEXT),
        sound_registry=_single_candidate_registry(tmp_path),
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
        events=[{"type": "footstep", "entity_id": 1, "tiletype": "grass"}],
    )
    session.process_message(state)  # must not raise


def test_footstep_with_unmapped_tiletype_is_silently_skipped(session):
    session.engine = MagicMock()
    state = StateDelta(
        entities=[{"id": 1, "x": 5.0, "y": 5.0, "z": 0.0, "facing": 0.0, "hp": 100.0, "state": "alive"}],
        events=[{"type": "footstep", "entity_id": 1, "tiletype": "lava"}],
    )
    session.process_message(state)  # not in the fake registry -- no crash, no play() call
    session.engine.play.assert_not_called()


def test_death_event_speaks_combat_priority(session):
    state = StateDelta(entities=[], events=[{"type": "death", "entity_id": 2, "killer_id": 1}])
    session.process_message(state)
    session.speech.output.assert_called_once()
    args, _kwargs = session.speech.output.call_args
    assert "eliminated" in args[0]


def test_own_death_gets_personalized_narration(session):
    state = StateDelta(entities=[], events=[{"type": "death", "entity_id": 1, "killer_id": 2}])
    session.process_message(state)
    assert "You were eliminated" in session.speech.output.call_args[0][0]


def test_own_kill_gets_personalized_narration(session):
    state = StateDelta(entities=[], events=[{"type": "death", "entity_id": 2, "killer_id": 1}])
    session.process_message(state)
    assert "Target eliminated" in session.speech.output.call_args[0][0]


def test_third_party_death_gets_generic_narration(session):
    state = StateDelta(entities=[], events=[{"type": "death", "entity_id": 2, "killer_id": 3}])
    session.process_message(state)
    assert "Entity 2 was eliminated" in session.speech.output.call_args[0][0]


class TestGunshotAudio:
    def test_shot_fired_plays_positioned_gunshot(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[{"id": 1, "x": 5.0, "y": 5.0, "z": 0.0, "facing": 0.0, "hp": 100.0, "state": "alive"}],
            events=[{"type": "shot_fired", "entity_id": 1, "weapon_id": "grenner_p9"}],
        )
        session.process_message(state)
        session.engine.play.assert_called_once_with(
            str(session.sounds_dir / "weapon_grenner_p9_fire.wav"),
            SoundCategory.COMBAT,
            position=(5.0, 5.0, 0.0),
            loop=False,
        )

    def test_shot_fired_for_unknown_shooter_is_ignored(self, session):
        session.engine = MagicMock()
        state = StateDelta(entities=[], events=[{"type": "shot_fired", "entity_id": 99, "weapon_id": "x"}])
        session.process_message(state)
        session.engine.play.assert_not_called()

    def test_gunshot_playback_error_does_not_raise(self, session):
        session.engine = MagicMock()
        session.engine.play.side_effect = RuntimeError("boom")
        state = StateDelta(
            entities=[{"id": 1, "x": 0, "y": 0, "z": 0, "facing": 0, "hp": 100, "state": "alive"}],
            events=[{"type": "shot_fired", "entity_id": 1, "weapon_id": "grenner_p9"}],
        )
        session.process_message(state)  # must not raise

    def test_shot_fired_with_unmapped_weapon_is_silently_skipped(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[{"id": 1, "x": 0, "y": 0, "z": 0, "facing": 0, "hp": 100, "state": "alive"}],
            events=[{"type": "shot_fired", "entity_id": 1, "weapon_id": "totally_unmapped_weapon"}],
        )
        session.process_message(state)
        session.engine.play.assert_not_called()


class TestDamageFeedback:
    def test_own_damage_plays_hurt_cue_not_speech(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[{"type": "damage", "entity_id": 1, "shooter_id": 2, "damage": 22.0, "hp": 78.0}],
        )
        session.process_message(state)
        session.engine.play.assert_called_once_with(
            str(session.sounds_dir / "player_hurt.wav"), SoundCategory.UI, loop=False
        )
        # per-hit speech can't keep up with fast combat -- must not speak
        # (78 hp is above LOW_HEALTH_THRESHOLD, so no low-health warning either)
        session.speech.output.assert_not_called()

    def test_own_damage_below_threshold_speaks_low_health_once(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[{"type": "damage", "entity_id": 1, "shooter_id": 2, "damage": 80.0, "hp": 20.0}],
        )
        session.process_message(state)
        session.speech.output.assert_called_once()
        assert "low health" in session.speech.output.call_args[0][0].lower()

    def test_low_health_warning_does_not_repeat_every_hit(self, session):
        session.engine = MagicMock()
        for hp in (20.0, 15.0, 10.0):
            state = StateDelta(
                entities=[],
                events=[{"type": "damage", "entity_id": 1, "shooter_id": 2, "damage": 5.0, "hp": hp}],
            )
            session.process_message(state)
        session.speech.output.assert_called_once()  # only the first crossing spoke

    def test_low_health_warning_can_fire_again_after_recovering(self, session):
        session.engine = MagicMock()
        low = StateDelta(
            entities=[],
            events=[{"type": "damage", "entity_id": 1, "shooter_id": 2, "damage": 80.0, "hp": 20.0}],
        )
        session.process_message(low)
        # health recovers above the threshold via a normal state snapshot (e.g. a heal/respawn)
        recovered = StateDelta(
            entities=[{"id": 1, "x": 0, "y": 0, "z": 0, "facing": 0, "hp": 100.0, "state": "alive"}]
        )
        session.process_message(recovered)
        low_again = StateDelta(
            entities=[],
            events=[{"type": "damage", "entity_id": 1, "shooter_id": 2, "damage": 80.0, "hp": 15.0}],
        )
        session.process_message(low_again)
        assert session.speech.output.call_count == 2

    def test_own_hit_confirmation_plays_ui_sound(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[{"type": "damage", "entity_id": 2, "shooter_id": 1, "damage": 20.0, "hp": 80.0}],
        )
        session.process_message(state)
        session.engine.play.assert_called_once_with(
            str(session.sounds_dir / "hitmarker.wav"), SoundCategory.UI, loop=False
        )
        session.speech.output.assert_not_called()  # hit confirm is a sound cue, not speech

    def test_damage_between_others_is_silent(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[{"type": "damage", "entity_id": 2, "shooter_id": 3, "damage": 10.0, "hp": 90.0}],
        )
        session.process_message(state)
        session.speech.output.assert_not_called()
        session.engine.play.assert_not_called()

    def test_hitmarker_playback_error_does_not_raise(self, session):
        session.engine = MagicMock()
        session.engine.play.side_effect = RuntimeError("boom")
        state = StateDelta(
            entities=[],
            events=[{"type": "damage", "entity_id": 2, "shooter_id": 1, "damage": 10.0, "hp": 90.0}],
        )
        session.process_message(state)  # must not raise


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
        network=FakeNetwork(), reader=MagicMock(), writer=MagicMock(), channel=MagicMock(),
        entity_id=1, start_x=0, start_y=0, start_z=0, keymap=KeyMap(), speech=None,
        map_data=parse_map(MAP_TEXT),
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
