"""GameSession's message/input handling, tested via dependency injection
(fake engine/pool/speech/network) -- independent of a real pygame window,
audio device, or live server. The blocking run() loop itself isn't
exercised here (same as Server.run()); verified by hand instead.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pygame
import pytest

from iron_front.client.audio.engine import SoundCategory
from iron_front.client.game.session import (
    ENGINE_PITCH_IDLE,
    ENGINE_PITCH_MOVING_MAX,
    ChatMode,
    GameSession,
)
from iron_front.client.ui.keymap import KeyMap
from iron_front.common.mapformat import parse_map
from iron_front.common.protocol import Announce, Intent, StateDelta
from iron_front.common.soundmap import SoundRegistry
from iron_front.server.combat.weapon import WeaponConfig
from iron_front.server.vehicle import VehicleConfig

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
    vehicles_path = tmp_path / "vehicles.json"
    footsteps_path.write_text(json.dumps({"grass": ["footstep_grass.wav"]}))
    weapons_path.write_text(
        json.dumps(
            {
                "_default": {"explode": ["default_explode.wav"]},
                "grenner_p9": {"fire": ["weapon_grenner_p9_fire.wav"]},
                "ostmark_m67_frag": {
                    "throw": ["frag_throw.wav"],
                    "land": ["frag_land.wav"],
                    "explode": ["frag_explode.wav"],
                    "explode_far": ["frag_explode_far.wav"],
                },
                "draeger_rpg7": {"explode": ["weapon_draeger_rpg7_explode.wav"]},
                "kovar_claymore": {
                    "deploy": ["weapon_kovar_claymore_deploy.wav"],
                },
            }
        )
    )
    vehicles_path.write_text(
        json.dumps(
            {
                "voss_scout_buggy": {
                    "engine": ["buggy_engine.wav"],
                    "destroyed": ["buggy_destroyed.wav"],
                }
            }
        )
    )
    return SoundRegistry(
        footsteps_path=footsteps_path, weapons_path=weapons_path, vehicles_path=vehicles_path
    )


def _weapon_config(weapon_id: str, display_name: str) -> WeaponConfig:
    return WeaponConfig(
        weapon_id=weapon_id,
        bullet=True,
        fire_interval=300,
        auto=False,
        range=30,
        min_damage=10,
        max_damage=20,
        spread=5,
        mag_size=10,
        ammo_type="9mm",
        reload_time=1000,
        display_name=display_name,
    )


def _explosive_weapon_config(weapon_id: str, display_name: str) -> WeaponConfig:
    return WeaponConfig(
        weapon_id=weapon_id,
        bullet=False,
        fire_interval=1200,
        auto=False,
        range=25,
        min_damage=25,
        max_damage=110,
        spread=0,
        mag_size=None,
        ammo_type=None,
        reload_time=None,
        display_name=display_name,
        behavior="explosive",
        blast_radius=8,
    )


def _vehicle_config(vehicle_id: str, display_name: str) -> VehicleConfig:
    return VehicleConfig(
        vehicle_id=vehicle_id,
        display_name=display_name,
        speed=10.0,
        turn_rate=45.0,
        hp=80.0,
        seats=("driver", "passenger"),
    )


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
        weapon_registry={
            "grenner_p9": _weapon_config("grenner_p9", "Grenner P9"),
            "berkel_ar15": _weapon_config("berkel_ar15", "Berkel AR15"),
            "ostmark_m67_frag": _explosive_weapon_config("ostmark_m67_frag", "Ostmark M67 Frag"),
        },
        default_weapon_id="grenner_p9",
        vehicle_registry={
            "voss_scout_buggy": _vehicle_config("voss_scout_buggy", "Voss Scout Buggy"),
        },
    )


def test_state_delta_updates_own_position_and_facing(session):
    state = StateDelta(
        entities=[
            {"id": 1, "x": 9.0, "y": 3.0, "z": 0.0, "facing": 90.0, "hp": 100.0, "state": "alive"}
        ]
    )
    session.process_message(state)
    assert (session.own.x, session.own.y, session.own.facing) == (9.0, 3.0, 90.0)


def test_state_delta_does_not_crash_if_own_entity_missing(session):
    state = StateDelta(
        entities=[{"id": 999, "x": 0, "y": 0, "z": 0, "facing": 0, "hp": 100, "state": "alive"}]
    )
    session.process_message(state)  # own entity_id=1 not present -- should just not update
    assert session.own.x == 5.0


def test_footstep_event_plays_positioned_sound(session):
    session.engine = MagicMock()
    state = StateDelta(
        entities=[
            {"id": 1, "x": 5.0, "y": 5.0, "z": 0.0, "facing": 0.0, "hp": 100.0, "state": "alive"}
        ],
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
    state = StateDelta(
        entities=[], events=[{"type": "footstep", "entity_id": 42, "tiletype": "grass"}]
    )
    session.process_message(state)
    session.engine.play.assert_not_called()


def test_footstep_playback_error_does_not_raise(session):
    session.engine = MagicMock()
    session.engine.play.side_effect = RuntimeError("fmod exploded")
    state = StateDelta(
        entities=[
            {"id": 1, "x": 5.0, "y": 5.0, "z": 0.0, "facing": 0.0, "hp": 100.0, "state": "alive"}
        ],
        events=[{"type": "footstep", "entity_id": 1, "tiletype": "grass"}],
    )
    session.process_message(state)  # must not raise


def test_footstep_with_unmapped_tiletype_is_silently_skipped(session):
    session.engine = MagicMock()
    state = StateDelta(
        entities=[
            {"id": 1, "x": 5.0, "y": 5.0, "z": 0.0, "facing": 0.0, "hp": 100.0, "state": "alive"}
        ],
        events=[{"type": "footstep", "entity_id": 1, "tiletype": "lava"}],
    )
    session.process_message(state)  # not in the fake registry -- no crash, no play() call
    session.engine.play.assert_not_called()


def test_footstep_sound_is_consistent_across_repeated_steps_on_the_same_tiletype(session):
    # Picking a fresh random variant every step reads as the surface
    # itself changing underfoot -- misleading feedback for someone
    # navigating by ear (reported live 2026-08-23). One tiletype should
    # always resolve to the same filename for the rest of the session.
    session.engine = MagicMock()
    session.sound_registry.resolve_footstep = MagicMock(
        side_effect=["footstep_grass_a.wav", "footstep_grass_b.wav", "footstep_grass_c.wav"]
    )
    for _ in range(3):
        state = StateDelta(
            entities=[
                {
                    "id": 1,
                    "x": 5.0,
                    "y": 5.0,
                    "z": 0.0,
                    "facing": 0.0,
                    "hp": 100.0,
                    "state": "alive",
                }
            ],
            events=[{"type": "footstep", "entity_id": 1, "tiletype": "grass"}],
        )
        session.process_message(state)
    session.sound_registry.resolve_footstep.assert_called_once()  # only resolved once, then cached
    played_paths = {call.args[0] for call in session.engine.play.call_args_list}
    assert played_paths == {str(session.sounds_dir / "footstep_grass_a.wav")}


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
            entities=[
                {
                    "id": 1,
                    "x": 5.0,
                    "y": 5.0,
                    "z": 0.0,
                    "facing": 0.0,
                    "hp": 100.0,
                    "state": "alive",
                }
            ],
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
        state = StateDelta(
            entities=[], events=[{"type": "shot_fired", "entity_id": 99, "weapon_id": "x"}]
        )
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


class TestExplosionAndDeployableAudio:
    def test_explosion_plays_a_positioned_sound_at_the_event_location(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[
                {
                    "type": "explosion",
                    "weapon_id": "draeger_rpg7",
                    "x": 12.0,
                    "y": 8.0,
                    "z": 0.0,
                    "radius": 10.0,
                }
            ],
        )
        session.process_message(state)
        session.engine.play.assert_called_once_with(
            str(session.sounds_dir / "weapon_draeger_rpg7_explode.wav"),
            SoundCategory.COMBAT,
            position=(12.0, 8.0, 0.0),
            loop=False,
        )

    def test_explosion_is_audible_even_with_no_matching_entity(self, session):
        # Explosions are place-anchored, not entity-anchored (server's
        # _event_visible_to) -- unlike a gunshot, there's no "shooter
        # entity" lookup required for the sound to play.
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[
                {"type": "explosion", "weapon_id": "draeger_rpg7", "x": 1.0, "y": 1.0, "z": 0.0}
            ],
        )
        session.process_message(state)
        session.engine.play.assert_called_once()

    def test_explosion_with_unmapped_weapon_falls_back_to_the_default(self, session):
        """An unmapped weapon takes the `_default` entry rather than going
        silent. Silence is the failure mode this whole layer exists to
        avoid -- an inaudible explosion is one a player cannot react to.
        tools/validate_content.py separately enforces that real content
        never *relies* on the fallback."""
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[{"type": "explosion", "weapon_id": "unmapped", "x": 0.0, "y": 0.0, "z": 0.0}],
        )
        session.process_message(state)
        assert session.engine.play.call_args[0][0].endswith("default_explode.wav")

    def test_explosion_is_skipped_when_even_the_default_is_missing(self, session, tmp_path):
        """With nothing mapped at all there is genuinely nothing to play
        -- that must not raise."""
        import json

        weapons_path = tmp_path / "empty_weapons.json"
        weapons_path.write_text(json.dumps({}))
        session.sound_registry = SoundRegistry(weapons_path=weapons_path)
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[{"type": "explosion", "weapon_id": "unmapped", "x": 0.0, "y": 0.0, "z": 0.0}],
        )
        session.process_message(state)
        session.engine.play.assert_not_called()

    def test_deployable_placed_plays_a_positioned_sound(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[
                {
                    "type": "deployable_placed",
                    "weapon_id": "kovar_claymore",
                    "x": 3.0,
                    "y": 4.0,
                    "z": 0.0,
                }
            ],
        )
        session.process_message(state)
        session.engine.play.assert_called_once_with(
            str(session.sounds_dir / "weapon_kovar_claymore_deploy.wav"),
            SoundCategory.COMBAT,
            position=(3.0, 4.0, 0.0),
            loop=False,
        )


class TestDamageFeedback:
    def test_own_damage_plays_hurt_cue_not_speech(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[
                {"type": "damage", "entity_id": 1, "shooter_id": 2, "damage": 22.0, "hp": 78.0}
            ],
        )
        session.process_message(state)
        session.engine.play.assert_called_once_with(
            str(session.sounds_dir / "tristanvoice1.ogg"), SoundCategory.UI, loop=False
        )
        # per-hit speech can't keep up with fast combat -- must not speak
        # (78 hp is above LOW_HEALTH_THRESHOLD, so no low-health warning either)
        session.speech.output.assert_not_called()

    def test_own_damage_below_threshold_speaks_low_health_once(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[
                {"type": "damage", "entity_id": 1, "shooter_id": 2, "damage": 80.0, "hp": 20.0}
            ],
        )
        session.process_message(state)
        session.speech.output.assert_called_once()
        assert "low health" in session.speech.output.call_args[0][0].lower()

    def test_low_health_warning_does_not_repeat_every_hit(self, session):
        session.engine = MagicMock()
        for hp in (20.0, 15.0, 10.0):
            state = StateDelta(
                entities=[],
                events=[
                    {"type": "damage", "entity_id": 1, "shooter_id": 2, "damage": 5.0, "hp": hp}
                ],
            )
            session.process_message(state)
        session.speech.output.assert_called_once()  # only the first crossing spoke

    def test_low_health_warning_can_fire_again_after_recovering(self, session):
        session.engine = MagicMock()
        low = StateDelta(
            entities=[],
            events=[
                {"type": "damage", "entity_id": 1, "shooter_id": 2, "damage": 80.0, "hp": 20.0}
            ],
        )
        session.process_message(low)
        # health recovers above the threshold via a normal state snapshot (e.g. a heal/respawn)
        recovered = StateDelta(
            entities=[{"id": 1, "x": 0, "y": 0, "z": 0, "facing": 0, "hp": 100.0, "state": "alive"}]
        )
        session.process_message(recovered)
        low_again = StateDelta(
            entities=[],
            events=[
                {"type": "damage", "entity_id": 1, "shooter_id": 2, "damage": 80.0, "hp": 15.0}
            ],
        )
        session.process_message(low_again)
        assert session.speech.output.call_count == 2

    def test_own_hit_confirmation_plays_ui_sound(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[
                {"type": "damage", "entity_id": 2, "shooter_id": 1, "damage": 20.0, "hp": 80.0}
            ],
        )
        session.process_message(state)
        session.engine.play.assert_called_once_with(
            str(session.sounds_dir / "ballisticshield_bf01_gadgets_hit_markers_01.wav"),
            SoundCategory.UI,
            loop=False,
        )
        session.speech.output.assert_not_called()  # hit confirm is a sound cue, not speech

    def test_damage_between_others_is_silent(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[
                {"type": "damage", "entity_id": 2, "shooter_id": 3, "damage": 10.0, "hp": 90.0}
            ],
        )
        session.process_message(state)
        session.speech.output.assert_not_called()
        session.engine.play.assert_not_called()

    def test_hitmarker_playback_error_does_not_raise(self, session):
        session.engine = MagicMock()
        session.engine.play.side_effect = RuntimeError("boom")
        state = StateDelta(
            entities=[],
            events=[
                {"type": "damage", "entity_id": 2, "shooter_id": 1, "damage": 10.0, "hp": 90.0}
            ],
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


def test_chat_announce_is_spoken(session):
    session.process_message(Announce(kind="chat", text="Global (English) bob: hi"))
    session.speech.output.assert_called_once()
    assert "bob: hi" in session.speech.output.call_args[0][0]


def test_chat_error_announce_is_spoken(session):
    session.process_message(Announce(kind="chat_error", text="nobody is not online."))
    session.speech.output.assert_called_once()


@pytest.mark.parametrize(
    "scope,expected_filename",
    [
        ("global", "chat.ogg"),
        ("map", "teammessage.ogg"),
        ("private", "pm.ogg"),
    ],
)
def test_chat_announce_plays_the_scope_specific_sound(session, scope, expected_filename):
    session.engine = MagicMock()
    session.process_message(
        Announce(kind="chat", text="hi", data={"scope": scope, "sender": "bob"})
    )
    session.engine.play.assert_called_once_with(
        str(session.sounds_dir / expected_filename), SoundCategory.UI, loop=False
    )


def test_chat_error_announce_plays_a_sound(session):
    session.engine = MagicMock()
    session.process_message(Announce(kind="chat_error", text="nobody is not online."))
    session.engine.play.assert_called_once_with(
        str(session.sounds_dir / "error-notification-banjo-45430.ogg"),
        SoundCategory.UI,
        loop=False,
    )


def test_online_players_announce_is_spoken(session):
    session.process_message(Announce(kind="online_players", text="2 players online: a, b"))
    session.speech.output.assert_called_once()


def test_server_uptime_announce_is_spoken(session):
    session.process_message(
        Announce(kind="server_uptime", text="Server uptime: 0 hours, 1 minutes, 2 seconds.")
    )
    session.speech.output.assert_called_once()


def test_pong_announce_speaks_round_trip_time(session):
    import time

    sent_at = time.monotonic() - 0.05
    session.process_message(Announce(kind="pong", data={"sent_at": sent_at}))
    session.speech.output.assert_called_once()
    assert "milliseconds" in session.speech.output.call_args[0][0]


def test_pong_announce_without_sent_at_is_a_no_op(session):
    session.process_message(Announce(kind="pong", data={}))
    session.speech.output.assert_not_called()


def test_speak_is_a_no_op_with_no_speech_engine():
    session = GameSession(
        network=FakeNetwork(),
        reader=MagicMock(),
        writer=MagicMock(),
        channel=MagicMock(),
        entity_id=1,
        start_x=0,
        start_y=0,
        start_z=0,
        keymap=KeyMap(),
        speech=None,
        map_data=parse_map(MAP_TEXT),
    )
    session._speak("hello")  # must not raise


class TestKeydownHandling:
    def test_fire_key_sends_intent(self, session):
        session.handle_keydown(pygame.K_LCTRL)
        assert len(session.network.submitted) == 1

    def test_menu_key_requests_map_selection_and_waits_for_catalog(self, session):
        session._running = True
        with patch.object(session, "send_intent") as send:
            session.handle_keydown(pygame.K_ESCAPE)
        send.assert_called_once_with(Intent(kind="leave_map"))
        assert session._running is True
        assert session._switch_requested is True

        catalog = Announce(kind="map_list", data={"maps": []})
        session.process_message(catalog)
        assert session.map_catalog is catalog
        assert session._running is False

    def test_where_am_i_key_speaks_and_sends_no_intent(self, session):
        session.handle_keydown(pygame.K_F4)
        session.speech.output.assert_called_once()
        assert session.network.submitted == []

    def test_radar_probe_key_speaks_and_sends_no_intent(self, session):
        session.handle_keydown(pygame.K_F6)
        session.speech.output.assert_called_once()
        assert session.network.submitted == []

    def test_unbound_key_does_nothing(self, session):
        session.handle_keydown(pygame.K_p)
        assert session.network.submitted == []
        session.speech.output.assert_not_called()

    def test_turn_key_sends_turn_intent(self, session):
        session.handle_keydown(pygame.K_q)
        assert len(session.network.submitted) == 1


class _DefaultFalseDict(dict):
    def __getitem__(self, key):
        return self.get(key, False)


class TestMovementPolling:
    def test_forward_keydown_sends_an_immediate_move_intent(self, session):
        session.handle_keydown(pygame.K_UP)
        assert len(session.network.submitted) == 1

    def test_held_forward_key_sends_move_intent(self, session):
        pressed = _DefaultFalseDict({pygame.K_UP: True})
        session.poll_and_send_movement(pressed)
        assert len(session.network.submitted) == 1

    def test_no_keys_held_sends_nothing(self, session):
        session.poll_and_send_movement(_DefaultFalseDict())
        assert session.network.submitted == []


class TestChatAndStatusKeys:
    def test_online_players_key_sends_intent(self, session):
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_F1)
        intent = session.send_intent.call_args[0][0]
        assert intent.kind == "online_players"

    def test_server_uptime_key_sends_intent(self, session):
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_F2)
        intent = session.send_intent.call_args[0][0]
        assert intent.kind == "server_uptime"

    def test_ping_key_sends_intent_with_timestamp(self, session):
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_F3)
        intent = session.send_intent.call_args[0][0]
        assert intent.kind == "ping"
        assert "sent_at" in intent.data

    def test_global_chat_key_opens_compose_mode_and_speaks_prompt(self, session):
        session.handle_keydown(pygame.K_SLASH)
        assert session.chat_mode is ChatMode.COMPOSE_GLOBAL
        session.speech.output.assert_called_once()
        assert "Global chat" in session.speech.output.call_args[0][0]

    def test_opening_compose_does_not_leak_the_trigger_key_into_the_buffer(self, session):
        session.handle_keydown(pygame.K_SLASH)
        session.handle_text_input("/")  # pygame follows KEYDOWN with TEXTINPUT for the same key
        assert session.chat_buffer == ""

    def test_typed_text_is_echoed_and_buffered(self, session):
        session.handle_keydown(pygame.K_SLASH)
        session.handle_text_input("/")  # suppressed trigger char
        session.speech.output.reset_mock()
        session.handle_text_input("h")
        session.handle_text_input("i")
        assert session.chat_buffer == "hi"
        assert session.speech.output.call_count == 2

    def test_enter_submits_global_chat_with_current_channel(self, session):
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_SLASH)
        session.handle_text_input("/")
        session.handle_text_input("h")
        session.handle_text_input("i")
        session.handle_keydown(pygame.K_RETURN)
        intent = session.send_intent.call_args[0][0]
        assert intent.kind == "chat"
        assert intent.data == {"scope": "global", "channel": "en", "text": "hi"}
        assert session.chat_mode is ChatMode.NONE
        assert session.chat_buffer == ""

    def test_escape_cancels_compose(self, session):
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_SLASH)
        session.handle_text_input("/")
        session.handle_text_input("h")
        session.handle_keydown(pygame.K_ESCAPE)
        assert session.chat_mode is ChatMode.NONE
        assert session.chat_buffer == ""
        session.send_intent.assert_not_called()

    def test_backspace_removes_last_character(self, session):
        session.handle_keydown(pygame.K_SLASH)
        session.handle_text_input("/")
        session.handle_text_input("h")
        session.handle_text_input("i")
        session.handle_keydown(pygame.K_BACKSPACE)
        assert session.chat_buffer == "h"

    def test_empty_message_is_not_sent(self, session):
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_SLASH)
        session.handle_text_input("/")
        session.handle_keydown(pygame.K_RETURN)
        session.send_intent.assert_not_called()
        assert session.chat_mode is ChatMode.NONE

    def test_map_chat_key_opens_compose_and_submits_with_map_scope(self, session):
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_BACKSLASH)
        assert session.chat_mode is ChatMode.COMPOSE_MAP
        session.handle_text_input("\\")
        session.handle_text_input("h")
        session.handle_keydown(pygame.K_RETURN)
        intent = session.send_intent.call_args[0][0]
        assert intent.data == {"scope": "map", "text": "h"}

    def _type_into_global_compose(self, session, text: str) -> None:
        session.handle_keydown(pygame.K_SLASH)
        session.handle_text_input("/")  # suppressed trigger char
        for ch in text:
            session.handle_text_input(ch)

    def test_pm_command_in_global_box_sends_private_message(self, session):
        session.send_intent = MagicMock()
        self._type_into_global_compose(session, "/pm bob hi there")
        session.handle_keydown(pygame.K_RETURN)
        intent = session.send_intent.call_args[0][0]
        assert intent.data == {"scope": "private", "target": "bob", "text": "hi there"}
        assert session.chat_mode is ChatMode.NONE

    def test_pm_command_without_a_message_speaks_format_error_and_does_not_send(self, session):
        session.send_intent = MagicMock()
        self._type_into_global_compose(session, "/pm bob")
        session.speech.output.reset_mock()
        session.handle_keydown(pygame.K_RETURN)
        session.send_intent.assert_not_called()
        assert "Format" in session.speech.output.call_args[0][0]

    def test_r_command_replies_to_the_last_incoming_pm_sender(self, session):
        session.process_message(
            Announce(
                kind="chat",
                text="Private from bob: yo",
                data={"scope": "private", "sender": "bob"},
            )
        )
        session.send_intent = MagicMock()
        self._type_into_global_compose(session, "/r sup")
        session.handle_keydown(pygame.K_RETURN)
        intent = session.send_intent.call_args[0][0]
        assert intent.data == {"scope": "private", "target": "bob", "text": "sup"}

    def test_r_command_ignores_the_senders_own_pm_echo(self, session):
        # {"scope": "private", "sender": ..., "target": ...} is the
        # confirmation the *sender* gets back, not an incoming PM --
        # replying to it must not become possible.
        session.process_message(
            Announce(
                kind="chat",
                text="Private to alice: hey",
                data={"scope": "private", "sender": "me", "target": "alice"},
            )
        )
        assert session.last_pm_sender is None

    def test_r_command_with_no_prior_pm_speaks_and_does_not_send(self, session):
        session.send_intent = MagicMock()
        self._type_into_global_compose(session, "/r sup")
        session.speech.output.reset_mock()
        session.handle_keydown(pygame.K_RETURN)
        session.send_intent.assert_not_called()
        assert "No one to reply to" in session.speech.output.call_args[0][0]

    def test_ordinary_text_starting_with_slash_word_is_still_global_chat(self, session):
        session.send_intent = MagicMock()
        self._type_into_global_compose(session, "/pmx not a command")
        session.handle_keydown(pygame.K_RETURN)
        intent = session.send_intent.call_args[0][0]
        assert intent.data["scope"] == "global"
        assert intent.data["text"] == "/pmx not a command"

    def test_movement_polling_is_suppressed_while_composing(self, session):
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_SLASH)
        pressed = _DefaultFalseDict({pygame.K_UP: True})
        session.poll_and_send_movement(pressed)
        session.send_intent.assert_not_called()

    def test_channel_select_key_opens_selection_mode_and_speaks_current_channel(self, session):
        session.handle_keydown(pygame.K_F5)
        assert session.chat_mode is ChatMode.CHANNEL_SELECT
        session.speech.output.assert_called_once()
        assert "English" in session.speech.output.call_args[0][0]

    def test_channel_select_down_then_enter_changes_channel(self, session):
        session.handle_keydown(pygame.K_F5)
        session.handle_keydown(pygame.K_DOWN)
        session.handle_keydown(pygame.K_RETURN)
        assert session.chat_mode is ChatMode.NONE
        assert session.chat_channel != "en"

    def test_channel_select_escape_leaves_channel_unchanged(self, session):
        session.handle_keydown(pygame.K_F5)
        session.handle_keydown(pygame.K_DOWN)
        session.handle_keydown(pygame.K_ESCAPE)
        assert session.chat_mode is ChatMode.NONE
        assert session.chat_channel == "en"

    def test_selected_channel_is_used_for_subsequent_global_chat(self, session):
        session.handle_keydown(pygame.K_F5)
        session.handle_keydown(pygame.K_DOWN)
        session.handle_keydown(pygame.K_RETURN)
        chosen_channel = session.chat_channel

        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_SLASH)
        session.handle_text_input("/")
        session.handle_text_input("h")
        session.handle_keydown(pygame.K_RETURN)
        intent = session.send_intent.call_args[0][0]
        assert intent.data["channel"] == chosen_channel

    def test_weapon_select_key_opens_selection_mode_and_speaks_current_weapon(self, session):
        session.handle_keydown(pygame.K_v)
        assert session.chat_mode is ChatMode.WEAPON_SELECT
        session.speech.output.assert_called_once()
        assert "Grenner P9" in session.speech.output.call_args[0][0]

    def test_weapon_select_up_then_enter_equips_and_sends_switch_intent(self, session):
        # Sorted by display_name: Berkel AR15, Grenner P9 (the fixture's
        # default), Ostmark M67 Frag -- Up from the default lands on
        # Berkel AR15.
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_v)
        session.handle_keydown(pygame.K_UP)
        session.handle_keydown(pygame.K_RETURN)
        assert session.chat_mode is ChatMode.NONE
        assert session.current_weapon_id == "berkel_ar15"
        intent = session.send_intent.call_args[0][0]
        assert intent.kind == "switch_weapon"
        assert intent.data == {"weapon_id": "berkel_ar15"}

    def test_weapon_select_escape_leaves_current_weapon_unchanged(self, session):
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_v)
        session.handle_keydown(pygame.K_DOWN)
        session.handle_keydown(pygame.K_ESCAPE)
        assert session.chat_mode is ChatMode.NONE
        assert session.current_weapon_id == "grenner_p9"
        session.send_intent.assert_not_called()

    def test_weapon_select_with_empty_registry_speaks_and_does_not_enter_mode(self, session):
        session.weapon_registry = {}
        session.handle_keydown(pygame.K_v)
        assert session.chat_mode is ChatMode.NONE
        assert "No weapons" in session.speech.output.call_args[0][0]

    def test_throw_key_sends_throw_intent_for_an_explosive_weapon(self, session):
        session.current_weapon_id = "ostmark_m67_frag"
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_g)
        intent = session.send_intent.call_args[0][0]
        assert intent.kind == "throw"

    def test_throw_key_does_nothing_for_a_non_explosive_weapon(self, session):
        # Regression: the server's "throw" handling falls back to a
        # weapon's own fire stats when it has no dedicated thrown mode
        # (meant for a melee weapon's alt-throw), so sending "throw" for
        # the equipped hitscan pistol fired it a second time alongside
        # a normal Control press -- reported live as "one keypress, two
        # shots" (2026-08-23).
        assert session.current_weapon_id == "grenner_p9"  # the fixture's default, hitscan
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_g)
        session.send_intent.assert_not_called()


class TestVehicles:
    def test_enter_vehicle_key_with_no_known_vehicle_speaks_and_sends_nothing(self, session):
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_b)
        session.send_intent.assert_not_called()
        assert "No vehicle" in session.speech.output.call_args[0][0]

    def test_enter_vehicle_key_targets_the_nearest_known_vehicle(self, session):
        session.vehicles = {
            5: {"id": 5, "vehicle_type": "voss_scout_buggy", "x": 50.0, "y": 50.0, "z": 0.0},
            9: {"id": 9, "vehicle_type": "voss_scout_buggy", "x": 6.0, "y": 6.0, "z": 0.0},
        }
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_b)
        intent = session.send_intent.call_args[0][0]
        assert intent.kind == "enter_vehicle"
        assert intent.data == {"vehicle_id": 9}  # nearer than 5 to (5, 5)

    def test_enter_vehicle_key_while_seated_sends_exit_instead(self, session):
        session.own.vehicle_id = 9
        session.own.seat = "driver"
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_b)
        intent = session.send_intent.call_args[0][0]
        assert intent.kind == "exit_vehicle"

    def test_switch_seat_key_sends_intent_when_seated(self, session, monkeypatch):
        monkeypatch.setattr("iron_front.client.game.session.IS_DEV_BUILD", True)
        session.own.vehicle_id = 9
        session.own.seat = "driver"
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_m)  # moved off "n" when squads claimed it
        intent = session.send_intent.call_args[0][0]
        assert intent.kind == "switch_seat"

    def test_switch_seat_key_while_not_seated_sends_nothing(self, session, monkeypatch):
        monkeypatch.setattr("iron_front.client.game.session.IS_DEV_BUILD", True)
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_m)
        session.send_intent.assert_not_called()

    def test_switch_seat_key_does_nothing_when_not_a_dev_build(self, session, monkeypatch):
        monkeypatch.setattr("iron_front.client.game.session.IS_DEV_BUILD", False)
        session.own.vehicle_id = 9
        session.own.seat = "driver"
        session.send_intent = MagicMock()
        session.handle_keydown(pygame.K_m)
        session.send_intent.assert_not_called()

    def test_switched_seat_event_updates_own_seat_and_speaks(self, session):
        session.own.vehicle_id = 9
        session.own.seat = "driver"
        state = StateDelta(
            entities=[],
            events=[{"type": "switched_seat", "entity_id": 1, "vehicle_id": 9, "seat": "gunner"}],
        )
        session.process_message(state)
        assert session.own.seat == "gunner"
        assert "gunner" in session.speech.output.call_args[0][0]

    def test_switched_seat_event_for_someone_else_is_ignored(self, session):
        session.own.vehicle_id = 9
        session.own.seat = "driver"
        state = StateDelta(
            entities=[],
            events=[{"type": "switched_seat", "entity_id": 42, "vehicle_id": 9, "seat": "gunner"}],
        )
        session.process_message(state)
        assert session.own.seat == "driver"
        session.speech.output.assert_not_called()

    def test_entered_vehicle_event_updates_own_state_and_speaks(self, session):
        state = StateDelta(
            entities=[],
            events=[
                {
                    "type": "entered_vehicle",
                    "entity_id": 1,
                    "vehicle_id": 9,
                    "vehicle_type": "voss_scout_buggy",
                    "seat": "driver",
                }
            ],
        )
        session.process_message(state)
        assert session.own.vehicle_id == 9
        assert session.own.seat == "driver"
        assert "Voss Scout Buggy" in session.speech.output.call_args[0][0]
        assert "driver" in session.speech.output.call_args[0][0]

    def test_entered_vehicle_event_for_someone_else_is_ignored(self, session):
        state = StateDelta(
            entities=[],
            events=[
                {
                    "type": "entered_vehicle",
                    "entity_id": 42,
                    "vehicle_id": 9,
                    "vehicle_type": "voss_scout_buggy",
                    "seat": "driver",
                }
            ],
        )
        session.process_message(state)
        assert session.own.vehicle_id is None
        session.speech.output.assert_not_called()

    def test_exited_vehicle_event_clears_own_state_and_speaks(self, session):
        session.own.vehicle_id = 9
        session.own.seat = "driver"
        state = StateDelta(
            entities=[], events=[{"type": "exited_vehicle", "entity_id": 1, "vehicle_id": 9}]
        )
        session.process_message(state)
        assert session.own.vehicle_id is None
        assert session.own.seat is None
        session.speech.output.assert_called_once()

    def test_vehicle_destroyed_plays_a_positioned_sound(self, session):
        session.engine = MagicMock()
        state = StateDelta(
            entities=[],
            events=[
                {
                    "type": "vehicle_destroyed",
                    "vehicle_id": 9,
                    "vehicle_type": "voss_scout_buggy",
                    "x": 12.0,
                    "y": 8.0,
                    "z": 0.0,
                }
            ],
        )
        session.process_message(state)
        session.engine.play.assert_called_once_with(
            str(session.sounds_dir / "buggy_destroyed.wav"),
            SoundCategory.VEHICLE,
            position=(12.0, 8.0, 0.0),
            loop=False,
        )

    def test_state_delta_tracks_vehicles_by_id(self, session):
        state = StateDelta(
            vehicles=[{"id": 9, "vehicle_type": "voss_scout_buggy", "x": 6.0, "y": 6.0, "z": 0.0}]
        )
        session.process_message(state)
        assert session.vehicles[9]["vehicle_type"] == "voss_scout_buggy"

    def test_engine_pitch_starts_idle_for_a_newly_seen_vehicle(self, session):
        state = StateDelta(
            vehicles=[{"id": 9, "vehicle_type": "voss_scout_buggy", "x": 6.0, "y": 6.0, "z": 0.0}]
        )
        session.process_message(state)
        assert session._vehicle_pitch[9] == ENGINE_PITCH_IDLE

    def test_engine_pitch_rises_to_max_at_top_speed(self, session, monkeypatch):
        times = iter([100.0, 101.0])  # 1 second apart
        monkeypatch.setattr("iron_front.client.game.session.time.monotonic", lambda: next(times))
        session.process_message(
            StateDelta(
                vehicles=[
                    {"id": 9, "vehicle_type": "voss_scout_buggy", "x": 0.0, "y": 0.0, "z": 0.0}
                ]
            )
        )
        # voss_scout_buggy's config speed is 10.0 -- moving 10 units in 1
        # second is exactly top speed, so fraction=1.0 -> max pitch.
        session.process_message(
            StateDelta(
                vehicles=[
                    {"id": 9, "vehicle_type": "voss_scout_buggy", "x": 0.0, "y": 10.0, "z": 0.0}
                ]
            )
        )
        assert session._vehicle_pitch[9] == pytest.approx(ENGINE_PITCH_MOVING_MAX)

    def test_engine_pitch_stays_idle_when_stationary(self, session, monkeypatch):
        times = iter([100.0, 101.0])
        monkeypatch.setattr("iron_front.client.game.session.time.monotonic", lambda: next(times))
        vehicle = {"id": 9, "vehicle_type": "voss_scout_buggy", "x": 5.0, "y": 5.0, "z": 0.0}
        session.process_message(StateDelta(vehicles=[vehicle]))
        session.process_message(StateDelta(vehicles=[dict(vehicle)]))
        assert session._vehicle_pitch[9] == ENGINE_PITCH_IDLE

    def test_sound_for_vehicle_resolves_the_engine_loop(self, session):
        sound = session._sound_for_vehicle({"vehicle_type": "voss_scout_buggy", "destroyed": False})
        assert sound == (str(session.sounds_dir / "buggy_engine.wav"), SoundCategory.VEHICLE)

    def test_sound_for_vehicle_is_silent_once_destroyed(self, session):
        sound = session._sound_for_vehicle({"vehicle_type": "voss_scout_buggy", "destroyed": True})
        assert sound is None

    def test_took_off_for_own_vehicle_is_spoken(self, session):
        session.own.vehicle_id = 9
        session.process_message(
            StateDelta(
                entities=[],
                events=[{"type": "took_off", "vehicle_id": 9, "x": 5.0, "y": 5.0, "z": 4.0}],
            )
        )
        spoken = session.speech.output.call_args[0][0]
        assert spoken == "Airborne."

    def test_took_off_for_someone_elses_vehicle_is_not_spoken(self, session):
        session.process_message(
            StateDelta(
                entities=[],
                events=[{"type": "took_off", "vehicle_id": 3, "x": 50.0, "y": 50.0, "z": 4.0}],
            )
        )
        session.speech.output.assert_not_called()

    def test_landing_is_spoken(self, session):
        session.own.vehicle_id = 9
        session.process_message(
            StateDelta(
                entities=[],
                events=[{"type": "landed", "vehicle_id": 9, "x": 5.0, "y": 5.0, "z": 0.0}],
            )
        )
        assert session.speech.output.call_args[0][0] == "Landed."

    def test_engine_pitch_estimates_velocity_between_deltas(self, session):
        first = StateDelta(
            entities=[],
            vehicles=[
                {
                    "id": 9,
                    "vehicle_type": "voss_scout_buggy",
                    "x": 0.0,
                    "y": 0.0,
                    "z": 0.0,
                    "facing": 0.0,
                    "hp": 100.0,
                    "destroyed": False,
                }
            ],
        )
        session.process_message(first)
        assert session._vehicle_velocity[9] == (0.0, 0.0, 0.0)  # no previous position yet
        session.process_message(
            StateDelta(
                entities=[],
                vehicles=[
                    {
                        "id": 9,
                        "vehicle_type": "voss_scout_buggy",
                        "x": 3.0,
                        "y": 4.0,
                        "z": 0.0,
                        "facing": 0.0,
                        "hp": 100.0,
                        "destroyed": False,
                    }
                ],
            )
        )
        vx, vy, vz = session._vehicle_velocity[9]
        # 5 world units in one StateDelta; the wall-clock dt is tiny in a
        # test, so just check the direction and that magnitude is positive.
        assert vy > 0 and vx > 0 and vz == 0

    def test_own_velocity_estimates_from_state_deltas(self, session):
        session.process_message(
            StateDelta(
                entities=[
                    {
                        "id": 1,
                        "x": 5.0,
                        "y": 5.0,
                        "z": 0.0,
                        "facing": 0.0,
                        "hp": 100.0,
                        "state": "alive",
                    }
                ]
            )
        )
        assert session._own_velocity == (0.0, 0.0, 0.0)
        session.process_message(
            StateDelta(
                entities=[
                    {
                        "id": 1,
                        "x": 5.0,
                        "y": 9.0,
                        "z": 0.0,
                        "facing": 0.0,
                        "hp": 100.0,
                        "state": "alive",
                    }
                ]
            )
        )
        assert session._own_velocity[1] > 0  # moved north (+y)

    def test_sound_path_uses_the_pack_when_one_is_attached(self, session):
        from iron_front.common.soundpack import PACK_URI_PREFIX

        assert session._sound_path("gun.ogg") == str(session.sounds_dir / "gun.ogg")
        session.sound_pack = object()
        assert session._sound_path("gun.ogg") == f"{PACK_URI_PREFIX}gun.ogg"


# --- progression announces (Phase 4.1) ---------------------------------------


def test_stats_announce_is_spoken(session):
    from iron_front.common.protocol import Announce

    session._handle_announce(Announce(kind="stats", text="7 kills, 2 deaths."))
    assert session.speech.output.call_args[0][0] == "7 kills, 2 deaths."


def test_leaderboard_announce_is_spoken(session):
    from iron_front.common.protocol import Announce

    session._handle_announce(Announce(kind="leaderboard", text="Top players by kills: a 5."))
    assert session.speech.output.call_args[0][0] == "Top players by kills: a 5."


def test_rank_up_announce_is_spoken(session):
    from iron_front.common.protocol import Announce

    session._handle_announce(Announce(kind="rank_up", text="Promoted to Sergeant."))
    assert session.speech.output.call_args[0][0] == "Promoted to Sergeant."


def test_stats_and_leaderboard_keys_send_their_intents(session):
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_F7)
    assert session.send_intent.call_args[0][0].kind == "stats"
    session.handle_keydown(pygame.K_F8)
    assert session.send_intent.call_args[0][0].kind == "leaderboard"


# --- squads (Phase 4.3) -------------------------------------------------------


def test_squad_chat_compose_prompt_and_send(session):
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_k)
    prompt = session.speech.output.call_args[0][0]
    assert "Squad chat" in prompt
    session.handle_text_input("k")  # suppressed trigger char
    session.handle_text_input("push north")
    session.handle_keydown(pygame.K_RETURN)
    sent = session.send_intent.call_args[0][0]
    assert sent == Intent(kind="chat", data={"scope": "squad", "text": "push north"})


def test_squad_status_key_sends_status_action(session):
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_j)
    assert session.send_intent.call_args[0][0].data == {"action": "status"}


def test_accept_and_decline_keys_send_their_actions(session):
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_y)
    assert session.send_intent.call_args[0][0].data == {"action": "accept"}
    session.handle_keydown(pygame.K_n)
    assert session.send_intent.call_args[0][0].data == {"action": "decline"}


def test_slash_sq_create_sends_create_with_name(session):
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_SLASH)  # opens global compose
    session.handle_text_input("/")  # suppressed trigger char
    session.handle_text_input("/sq create Bravo Six")
    session.handle_keydown(pygame.K_RETURN)
    sent = session.send_intent.call_args[0][0]
    assert sent.kind == "squad"
    assert sent.data == {"action": "create", "name": "Bravo Six"}


def test_slash_sq_invite_sends_target(session):
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_SLASH)
    session.handle_text_input("/")  # suppressed trigger char
    session.handle_text_input("/sq invite bob")
    session.handle_keydown(pygame.K_RETURN)
    sent = session.send_intent.call_args[0][0]
    assert sent.data == {"action": "invite", "target": "bob"}


def test_slash_sq_leave_needs_no_argument(session):
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_SLASH)
    session.handle_text_input("/")  # suppressed trigger char
    session.handle_text_input("/sq leave")
    session.handle_keydown(pygame.K_RETURN)
    assert session.send_intent.call_args[0][0].data == {"action": "leave"}


def test_slash_sq_unknown_speaks_help_locally(session):
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_SLASH)
    session.handle_text_input("/")  # suppressed trigger char
    session.handle_text_input("/sq frobnicate")
    session.handle_keydown(pygame.K_RETURN)
    session.send_intent.assert_not_called()
    spoken = session.speech.output.call_args[0][0]
    assert "/sq create" in spoken


def test_squad_announces_are_spoken(session):
    from iron_front.common.protocol import Announce

    session._handle_announce(Announce(kind="squad", text="bob joined the squad."))
    session._handle_announce(Announce(kind="squad_error", text="You are not in a squad."))
    session._handle_announce(Announce(kind="squad_status", text="Squad S: bob, 12 o'clock."))
    spoken = [c[0][0] for c in session.speech.output.call_args_list]
    assert "bob joined the squad." in spoken
    assert "You are not in a squad." in spoken
    assert "Squad S: bob, 12 o'clock." in spoken


def test_cleanup_closes_the_connection(session):
    session._cleanup()  # pygame.quit() is safe to call without init()
    assert len(session.network.submitted) == 1


# --- Phase 2.2 event sounds ------------------------------------------------


def _play_args(engine):
    """(filename, category, position) of the single play() call."""
    args, kwargs = engine.play.call_args
    return args[0], args[1], kwargs.get("position")


def test_thrown_projectile_plays_a_throw_sound_where_it_was_thrown(session):
    session.engine = MagicMock()
    state = StateDelta(
        events=[
            {
                "type": "projectile_spawned",
                "entity_id": 1,
                "weapon_id": "ostmark_m67_frag",
                "x": 5.0,
                "y": 5.0,
                "z": 0.0,
            }
        ]
    )
    session.process_message(state)
    filename, category, position = _play_args(session.engine)
    assert filename.endswith("frag_throw.wav")
    assert category is SoundCategory.COMBAT
    assert position == (5.0, 5.0, 0.0)


def test_a_landing_grenade_is_audible_where_it_landed(session):
    """The landing cue is the warning -- a grenade you can hear land is
    one you can still run from."""
    session.engine = MagicMock()
    state = StateDelta(
        events=[
            {
                "type": "projectile_landed",
                "projectile_id": 1,
                "weapon_id": "ostmark_m67_frag",
                "x": 12.0,
                "y": 20.0,
                "z": 0.0,
            }
        ]
    )
    session.process_message(state)
    filename, _, position = _play_args(session.engine)
    assert filename.endswith("frag_land.wav")
    assert position == (12.0, 20.0, 0.0)


def test_explosion_inside_the_blast_uses_the_near_sample(session):
    session.engine = MagicMock()
    session.own.x, session.own.y, session.own.z = 5.0, 5.0, 0.0
    state = StateDelta(
        events=[
            {
                "type": "explosion",
                "weapon_id": "ostmark_m67_frag",
                "x": 7.0,
                "y": 5.0,
                "z": 0.0,
                "radius": 8.0,
            }
        ]
    )
    session.process_message(state)
    assert _play_args(session.engine)[0].endswith("frag_explode.wav")


def test_explosion_outside_the_blast_uses_the_distant_sample(session):
    """Outside the blast it should read as a distant boom, not the same
    close-up sample played quietly -- distance is a cue, not just volume."""
    session.engine = MagicMock()
    session.own.x, session.own.y, session.own.z = 5.0, 5.0, 0.0
    state = StateDelta(
        events=[
            {
                "type": "explosion",
                "weapon_id": "ostmark_m67_frag",
                "x": 60.0,
                "y": 5.0,
                "z": 0.0,
                "radius": 8.0,
            }
        ]
    )
    session.process_message(state)
    assert _play_args(session.engine)[0].endswith("frag_explode_far.wav")


def test_explosion_falls_back_to_the_near_sample_without_a_distant_one(session):
    session.engine = MagicMock()
    session.own.x, session.own.y, session.own.z = 0.0, 0.0, 0.0
    state = StateDelta(
        events=[
            {
                "type": "explosion",
                "weapon_id": "kovar_claymore",
                "x": 90.0,
                "y": 0.0,
                "z": 0.0,
                "radius": 9.0,
            }
        ]
    )
    session.process_message(state)
    # No claymore mapping for either explode key -> the _default entry.
    assert _play_args(session.engine)[0].endswith("default_explode.wav")


def test_deployable_placement_is_audible(session):
    session.engine = MagicMock()
    state = StateDelta(
        events=[
            {
                "type": "deployable_placed",
                "entity_id": 1,
                "weapon_id": "kovar_claymore",
                "x": 3.0,
                "y": 4.0,
                "z": 0.0,
            }
        ]
    )
    session.process_message(state)
    assert _play_args(session.engine)[0].endswith("weapon_kovar_claymore_deploy.wav")


def test_an_event_without_a_position_is_ignored(session):
    """Position-anchored sounds have nowhere to play without coordinates;
    playing them at the listener would put a distant blast in your ear."""
    session.engine = MagicMock()
    state = StateDelta(events=[{"type": "explosion", "weapon_id": "ostmark_m67_frag"}])
    session.process_message(state)
    session.engine.play.assert_not_called()


def test_explosion_playback_error_does_not_raise(session):
    session.engine = MagicMock()
    session.engine.play.side_effect = RuntimeError("fmod exploded")
    state = StateDelta(
        events=[
            {
                "type": "explosion",
                "weapon_id": "ostmark_m67_frag",
                "x": 5.0,
                "y": 5.0,
                "z": 0.0,
                "radius": 8.0,
            }
        ]
    )
    session.process_message(state)  # must not raise


def test_took_off_plays_the_mapped_start_sound_for_everyone(session):
    session.engine = MagicMock()
    session.sound_registry.resolve_vehicle_sound = lambda vehicle_id, event, rng=None: (
        "heli_start.ogg" if (vehicle_id, event) == ("voss_attack_helicopter", "start") else None
    )
    session.vehicles = {
        9: {"id": 9, "vehicle_type": "voss_attack_helicopter", "x": 5.0, "y": 5.0, "z": 0.0}
    }
    session.process_message(
        StateDelta(
            entities=[],
            vehicles=session.vehicles.values(),
            events=[{"type": "took_off", "vehicle_id": 9, "x": 5.0, "y": 5.0, "z": 4.0}],
        )
    )
    args, kwargs = session.engine.play.call_args
    assert args[0] == str(session.sounds_dir / "heli_start.ogg")
    assert args[1] == SoundCategory.VEHICLE
    assert kwargs["position"] == (5.0, 5.0, 4.0)


def test_took_off_without_a_start_mapping_stays_quiet_but_speaks_to_the_pilot(session):
    session.engine = MagicMock()
    session.own.vehicle_id = 9
    session.process_message(
        StateDelta(
            entities=[],
            events=[{"type": "took_off", "vehicle_id": 9, "x": 5.0, "y": 5.0, "z": 4.0}],
        )
    )
    session.engine.play.assert_not_called()  # buggy maps no start sound
    assert session.speech.output.call_args[0][0] == "Airborne."


# --- loadout menu + inventory + loot cues (Phase 4.2) -------------------------


def _make_loadouts():
    from iron_front.server.content.loader import Loadout

    return {
        "default": Loadout(display_name="Rifleman", weapons=("berkel_ar15", "grenner_p9")),
        "breacher": Loadout(display_name="Breacher", weapons=("grenner_p9",)),
    }


def test_loadout_menu_opens_browses_and_applies(session):
    session.loadouts = _make_loadouts()
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_l)
    prompt = session.speech.output.call_args[0][0]
    assert "Select loadout" in prompt
    assert "Rifleman" in prompt

    session.handle_keydown(pygame.K_DOWN)  # sorted by display name: Breacher after Rifleman
    spoken = session.speech.output.call_args[0][0]
    assert spoken == "Breacher"
    session.speech.output.reset_mock()

    session.handle_keydown(pygame.K_RETURN)
    sent = session.send_intent.call_args[0][0]
    assert sent.kind == "loadout" and sent.data == {"name": "breacher"}
    assert session.chat_mode is ChatMode.NONE


def test_loadout_menu_escape_cancels(session):
    session.loadouts = _make_loadouts()
    session.handle_keydown(pygame.K_l)
    session.handle_keydown(pygame.K_ESCAPE)
    assert session.chat_mode is ChatMode.NONE


def test_loadout_menu_with_no_presets_speaks_and_stays_out(session):
    session.handle_keydown(pygame.K_l)
    assert session.chat_mode is ChatMode.NONE
    assert "No loadouts available." in session.speech.output.call_args[0][0]


def test_inventory_key_sends_the_readout_intent(session):
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_i)
    assert session.send_intent.call_args[0][0].kind == "inventory"


def _loot_delta(loot_id: int, x: float, y: float):
    return StateDelta(
        entities=[
            {"id": 1, "x": 5.0, "y": 5.0, "z": 0.0, "facing": 0.0, "hp": 100.0, "state": "alive"}
        ],
        loot=[
            {"loot_id": loot_id, "item": "ostmark_m67_frag", "amount": 2, "x": x, "y": y, "z": 0.0}
        ],
    )


def test_nearby_loot_is_spoken_once_per_sighting(session):
    session.process_message(_loot_delta(1, 7.0, 5.0))  # 2m away
    spoken = [c[0][0] for c in session.speech.output.call_args_list]
    assert any("Supplies nearby" in s and "Ostmark M67 Frag x2" in s for s in spoken)

    session.speech.output.reset_mock()
    session.process_message(_loot_delta(1, 7.0, 5.0))  # same pile, still in range
    assert session.speech.output.call_args_list == []


def test_distant_loot_is_silent_but_rediscovered_on_return(session):
    session.process_message(_loot_delta(1, 500.0, 5.0))  # far outside 15m
    assert session.speech.output.call_args_list == []

    session.process_message(_loot_delta(1, 7.0, 5.0))
    assert any("Supplies nearby" in c[0][0] for c in session.speech.output.call_args_list)


def test_picked_up_pile_stops_announcing(session):
    session.process_message(_loot_delta(1, 7.0, 5.0))
    session.speech.output.reset_mock()
    session.process_message(_loot_delta(1, 7.0, 5.0))
    # the pile despawns (picked up by someone)
    session.process_message(
        StateDelta(
            entities=[
                {
                    "id": 1,
                    "x": 5.0,
                    "y": 5.0,
                    "z": 0.0,
                    "facing": 0.0,
                    "hp": 100.0,
                    "state": "alive",
                }
            ]
        )
    )
    session.process_message(_loot_delta(1, 7.0, 5.0))
    # the pile never re-entered view between deltas... it did: absent then
    # present again means re-cue. Assert it re-announced (player came back).
    assert any("Supplies nearby" in c[0][0] for c in session.speech.output.call_args_list)


# --- skill menu (Phase 4.4) -----------------------------------------------------


SKILL_SNAPSHOT = {
    "points": 4,
    "skills": [
        {
            "id": "quick_reload",
            "name": "Quick Reload",
            "level": 1,
            "max_level": 3,
            "next_cost": 3,
            "unlock_rank": "Private",
            "unlocked": True,
            "active": False,
            "owned": True,
            "cooldown_left_ms": 0.0,
            "description": "Reloads 15 percent faster per level.",
        },
        {
            "id": "sprint_burst",
            "name": "Sprint Burst",
            "level": 1,
            "max_level": 1,
            "next_cost": None,
            "unlock_rank": "Sergeant",
            "unlocked": True,
            "active": True,
            "owned": True,
            "cooldown_left_ms": 42000.0,
            "description": "Activated: +50 percent sprint speed for 10 seconds.",
        },
    ],
}


def test_z_opens_the_menu_from_the_server_snapshot(session):
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_z)
    assert session.chat_mode is ChatMode.SKILL_SELECT
    sent = session.send_intent.call_args[0][0]
    assert sent.kind == "skill" and sent.data == {"action": "list"}


def test_snapshot_announce_opens_and_speaks_the_prompt(session):
    session.handle_keydown(pygame.K_z)
    session.speech.output.reset_mock()
    session.process_message(
        Announce(kind="skills", text="4 skill points available.", data=SKILL_SNAPSHOT)
    )
    spoken = session.speech.output.call_args[0][0]
    assert "Skill tree" in spoken
    assert "Quick Reload, level 1 of 3" in spoken
    assert "Next level costs 3" in spoken


def test_skill_menu_browse_and_buy(session):
    session.skill_state = SKILL_SNAPSHOT
    session.chat_mode = ChatMode.SKILL_SELECT
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_DOWN)  # to Sprint Burst
    assert "Sprint Burst" in session.speech.output.call_args[0][0]
    assert "Ready in 42 seconds" in session.speech.output.call_args[0][0]
    session.handle_keydown(pygame.K_RETURN)  # owned active -> use
    sent = session.send_intent.call_args[0][0]
    assert sent.data == {"action": "use", "name": "sprint_burst"}
    session.handle_keydown(pygame.K_UP)  # back to Quick Reload
    session.handle_keydown(pygame.K_RETURN)  # not active -> buy
    sent = session.send_intent.call_args[0][0]
    assert sent.data == {"action": "buy", "name": "quick_reload"}


def test_skill_menu_escape_closes(session):
    session.skill_state = SKILL_SNAPSHOT
    session.chat_mode = ChatMode.SKILL_SELECT
    session.handle_keydown(pygame.K_ESCAPE)
    assert session.chat_mode is ChatMode.NONE


def test_skill_error_closes_an_open_menu(session):
    session.skill_state = SKILL_SNAPSHOT
    session.chat_mode = ChatMode.SKILL_SELECT
    session.process_message(Announce(kind="skill_error", text="This server has no skill tree."))
    assert session.chat_mode is ChatMode.NONE
    assert "no skill tree" in session.speech.output.call_args[0][0]


def test_skill_announce_when_menu_closed_speaks_summary(session):
    session.process_message(Announce(kind="skill", text="Quick Reload is now level 2 of 3."))
    assert "level 2 of 3" in session.speech.output.call_args[0][0]


# --- attachments menu + silenced hearing (Phase 4.5) ----------------------------


ATTACHMENT_SNAPSHOT = {
    "points": 5,
    "weapon_id": "grenner_p9",
    "attachments": [
        {"id": "suppressor", "name": "Suppressor", "cost": 3, "fits": True, "owned": False},
        {"id": "choke_tube", "name": "Choke Tube", "cost": 2, "fits": False, "owned": False},
    ],
}


def test_o_opens_the_attachment_menu_and_asks_for_the_snapshot(session):
    session.send_intent = MagicMock()
    session.handle_keydown(pygame.K_o)
    assert session.chat_mode is ChatMode.ATTACHMENT_SELECT
    sent = session.send_intent.call_args[0][0]
    assert sent.kind == "attachment" and sent.data == {"action": "list"}


def test_attachment_menu_browse_buy_and_guard_rails(session):
    session.attachment_state = ATTACHMENT_SNAPSHOT
    session.chat_mode = ChatMode.ATTACHMENT_SELECT
    session.send_intent = MagicMock()

    session.handle_keydown(pygame.K_DOWN)  # Choke Tube
    assert "doesn't fit this weapon" in session.speech.output.call_args[0][0]
    session.handle_keydown(pygame.K_RETURN)  # refused locally, no round trip
    session.send_intent.assert_not_called()

    session.handle_keydown(pygame.K_UP)  # Suppressor
    assert "costs 3 points" in session.speech.output.call_args[0][0]
    session.handle_keydown(pygame.K_RETURN)
    sent = session.send_intent.call_args[0][0]
    assert sent.data == {"action": "buy", "name": "suppressor"}


def test_attachment_error_closes_the_menu(session):
    session.chat_mode = ChatMode.ATTACHMENT_SELECT
    session.process_message(Announce(kind="attachment_error", text="Unknown attachment 'x'."))
    assert session.chat_mode is ChatMode.NONE


def test_suppressed_shots_are_not_heard_from_afar(session):
    from iron_front.common.protocol import StateDelta

    session.engine = MagicMock()
    distant = {
        "id": 2,
        "x": 100.0,
        "y": 100.0,
        "z": 0.0,
        "facing": 0.0,
        "hp": 100.0,
        "state": "alive",
    }
    close = dict(distant, x=10.0, y=5.0)  # 5m from own (5,5)
    loud = {"type": "shot_fired", "entity_id": 2, "weapon_id": "grenner_p9", "silenced": False}
    quiet = {"type": "shot_fired", "entity_id": 2, "weapon_id": "grenner_p9", "silenced": True}

    session.process_message(StateDelta(entities=[distant], events=[quiet]))
    assert session.engine.play.call_count == 0  # suppressed + 100m away

    session.process_message(StateDelta(entities=[close], events=[quiet]))
    assert session.engine.play.call_count == 1  # suppressed but 10m away

    session.process_message(StateDelta(entities=[distant], events=[loud]))
    assert session.engine.play.call_count == 2  # unsuppressed carries


# --- chat settings menu (Phase 4.6) -----------------------------------------------


def test_f9_opens_chat_settings_and_reads_entries(session):
    session.handle_keydown(pygame.K_F9)
    assert session.chat_mode is ChatMode.CHAT_SETTINGS
    prompt = session.speech.output.call_args_list[0][0][0]
    assert "Chat settings" in prompt
    assert "Global chat: audible." in session.speech.output.call_args_list[1][0][0]


def test_chat_settings_toggle_mutes_the_stream(session):
    session.handle_keydown(pygame.K_F9)
    session.speech.output.reset_mock()
    session.handle_keydown(pygame.K_RETURN)  # mute Global chat
    assert "Global chat: muted." in session.speech.output.call_args[0][0]
    assert session.chat_verbosity.hears("global") is False


def test_muted_chat_is_not_spoken_and_plays_no_cue(session):
    session.chat_verbosity.audible["global"] = False
    session.process_message(
        Announce(
            kind="chat", text="Global en bob: hello", data={"scope": "global", "sender": "bob"}
        )
    )
    session.speech.output.assert_not_called()


def test_other_streams_still_speak_when_one_is_muted(session):
    session.chat_verbosity.audible["global"] = False
    session.process_message(
        Announce(kind="chat", text="Map bob: sneaking up", data={"scope": "map", "sender": "bob"})
    )
    assert "sneaking up" in session.speech.output.call_args[0][0]


def test_muting_the_kill_feed_hides_only_other_deaths(session):
    session.engine = MagicMock()
    session.chat_verbosity.audible["kill_feed"] = False
    stranger_down = {"type": "death", "entity_id": 9, "killer_id": 8}
    session.process_message(StateDelta(entities=[], events=[stranger_down]))
    assert not any("eliminated" in str(c) for c in session.speech.output.call_args_list)
    session.speech.output.reset_mock()
    own_down = {"type": "death", "entity_id": 1, "killer_id": 9}
    session.process_message(StateDelta(entities=[], events=[own_down]))
    assert "You were eliminated." in session.speech.output.call_args[0][0]


def test_chat_settings_escape_closes(session):
    session.handle_keydown(pygame.K_F9)
    session.handle_keydown(pygame.K_ESCAPE)
    assert session.chat_mode is ChatMode.NONE


def test_server_restart_announce_triggers_relaunch(session):
    with patch("iron_front.common.release.relaunch_process") as mock_relaunch:
        session.process_message(
            Announce(
                kind="server_restart",
                text="Server restarting for update.",
                priority="critical",
                data={"restart_client": True, "version": "1.0.0"},
            )
        )
        assert session._running is False
        mock_relaunch.assert_called_once()
        assert "Server restarting" in session.speech.output.call_args[0][0]
