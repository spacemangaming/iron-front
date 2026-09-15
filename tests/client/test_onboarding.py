"""Phase 8 onboarding: the coach advances on real gameplay events,
persists mid-tutorial progress, stays quiet when finished, and F10
replays/restarts. Plus the session wiring: intents and readouts feed
the coach; the spoken remap flow rebinds and persists keys."""
from __future__ import annotations

from unittest.mock import MagicMock

import pygame

from iron_front.client.game.onboarding import TUTORIAL_STEPS, TutorialCoach
from iron_front.client.ui.keymap import KeyMap


def _event_key(name: str) -> int:
    for code, key_name in pygame.key.get_pressed.__self__.items() if False else []:  # pragma: no cover
        ...
    raise AssertionError("helper unused; see maps below")


def test_coach_walks_all_steps_in_order(tmp_path):
    path = tmp_path / "tutorial.json"
    coach = TutorialCoach.load(path)
    assert coach.active
    lines = coach.notify("move")
    assert lines and "Step 2" in lines[0]
    for event in ("turn", "where", "radar", "fire"):
        assert coach.notify(event), f"step {event} should advance"
    lines = coach.notify("chat")
    assert "complete" in lines[0].lower()
    assert coach.done and not coach.active
    coach.save(path)

    # a finished tutorial stays quiet and resumes quiet
    again = TutorialCoach.load(path)
    assert again.done
    assert again.notify("move") == []


def test_coach_ignores_events_out_of_order(tmp_path):
    coach = TutorialCoach()
    assert coach.notify("chat") == []  # step 1 is move
    assert coach.notify("fire") == []


def test_coach_resumes_from_persisted_step(tmp_path):
    path = tmp_path / "tutorial.json"
    coach = TutorialCoach()
    coach.notify("move")
    coach.notify("turn")
    coach.save(path)
    resumed = TutorialCoach.load(path)
    assert resumed.step == 2
    assert "F4" in resumed.current_instruction() or "orientation" in (
        resumed.current_instruction() or ""
    ).lower()


def test_coach_replay_and_restart(tmp_path):
    coach = TutorialCoach()
    first = TUTORIAL_STEPS[0][1]
    assert coach.replay_or_restart() == [first]
    coach.notify("move")
    assert coach.replay_or_restart() == [TUTORIAL_STEPS[1][1]]
    for event in ("turn", "where", "radar", "fire", "chat"):
        coach.notify(event)
    assert coach.done
    restarted = coach.replay_or_restart()
    assert restarted and "restarted" in restarted[0].lower()
    assert coach.step == 0 and not coach.done


def test_broken_or_missing_file_is_a_fresh_tutorial(tmp_path):
    path = tmp_path / "tutorial.json"
    path.write_text("{not json", encoding="utf-8")
    coach = TutorialCoach.load(path)
    assert coach.active and coach.step == 0
    assert TutorialCoach.load(tmp_path / "absent.json").step == 0


def test_session_feeds_the_coach_and_persists(tmp_path):

    session = _session(tmp_path)
    session._tutorial_path = tmp_path / "tutorial.json"
    step1 = TUTORIAL_STEPS[0][1]
    session.tutorial = TutorialCoach()
    session._speak(step1)

    # a move intent advances the coach and speaks step 2
    session.send_intent(_intent("move"))
    spoken = session.speech.output.call_args_list[-1][0][0]
    assert "Step 2" in spoken
    # persisted mid-tutorial
    resumed = TutorialCoach.load(session._tutorial_path)
    assert resumed.step == 1

    # a turn intent takes us to the orientation step...
    session.send_intent(_intent("turn"))
    spoken = session.speech.output.call_args_list[-1][0][0]
    assert "Step 3" in spoken
    # ...which F4's where-am-i readout then completes
    session.handle_keydown(_key_for_name("f4"))
    spoken = session.speech.output.call_args_list[-1][0][0]
    assert "Step 4" in spoken


def test_remap_flow_rebinds_and_persists(tmp_path):
    session = _session(tmp_path)
    session._keymap_path = tmp_path / "keymap.json"
    session.handle_keydown(_key_for_name("f11"))
    assert session.chat_mode.value == "remap_pick"
    # browse down twice, pick, press the new key
    session.handle_keydown(_key_for_name("down"))
    session.handle_keydown(_key_for_name("down"))
    current = session._remap_actions[session._remap_index]
    session.handle_keydown(_key_for_name("return"))
    assert session.chat_mode.value == "remap_press"
    session.handle_keydown(_key_for_name("t"))
    assert session.chat_mode.value == "none"
    assert session.keymap.key_for_action(current) == "t"
    assert KeyMap.load(session._keymap_path).key_for_action(current) == "t"


def test_remap_refuses_conflicts_but_keeps_mode(tmp_path):
    session = _session(tmp_path)
    session.handle_keydown(_key_for_name("f11"))
    session.handle_keydown(_key_for_name("return"))  # first action: move_forward (up)
    assert session.chat_mode.value == "remap_press"
    session.handle_keydown(_key_for_name("control"))  # bound to fire
    spoken = session.speech.output.call_args_list[-1][0][0]
    assert "already bound" in spoken
    assert session.chat_mode.value == "remap_press"  # still waiting, nothing changed
    assert session.keymap.key_for_action(session._remap_pending) == "up"
    session.handle_keydown(_key_for_name("escape"))
    assert session.chat_mode.value == "none"


def _intent(kind: str):
    from iron_front.common.protocol import Intent

    return Intent(kind=kind, data={})


def _key_for_name(name: str) -> int:
    import pygame as pg

    from iron_front.client.game.pygame_keys import PYGAME_KEY_TO_NAME

    if name == "return":
        return pg.K_RETURN
    if name == "control":
        return pg.K_LCTRL
    for code, key_name in PYGAME_KEY_TO_NAME.items():
        if key_name == name:
            return code
    if hasattr(pg, f"K_{name}"):
        return getattr(pg, f"K_{name}")  # plain letters (K_t etc.) bind fine
    raise AssertionError(f"no pygame code for {name}")


def _session(tmp_path):
    from tests.client.test_game_session import (
        MAP_TEXT,
        FakeNetwork,
        _single_candidate_registry,
        _vehicle_config,
        _weapon_config,
        parse_map,
    )

    return _build_session(tmp_path, FakeNetwork, parse_map, MAP_TEXT,
                          _single_candidate_registry, _weapon_config, _vehicle_config)


def _build_session(tmp_path, FakeNetwork, parse_map, MAP_TEXT,
                   _single_candidate_registry, _weapon_config, _vehicle_config):
    from iron_front.client.game.session import GameSession
    from iron_front.client.ui.keymap import KeyMap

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
        weapon_registry={"grenner_p9": _weapon_config("grenner_p9", "Grenner P9")},
        default_weapon_id="grenner_p9",
        vehicle_registry={"voss_scout_buggy": _vehicle_config("voss_scout_buggy", "Voss Scout Buggy")},
    )
