"""Client-side staff surfaces (Phase 5): the /st setrole and
setoverride dispatchers, and Escape-to-stop-spectate (§5.4 -- the
server announces "Escape to stop", so Escape must not quit the game
while spectating)."""

import pygame
import pytest

from iron_front.client.game.session import GameSession
from iron_front.client.ui.keymap import KeyMap
from iron_front.common.mapformat import parse_map
from iron_front.common.protocol import Announce
from iron_front.common.soundmap import SoundRegistry

MAP_TEXT = "mapname:t\nmaxx:60\nmaxy:60\nmaxz:10\nplatform:0:60:0:60:0:grass\nzone:0:60:0:60:0:10:the field\n"


class RecordingNetwork:
    """Captures the intents the session would send instead of closing
    them -- lets tests assert on the exact wire payload."""

    def __init__(self) -> None:
        self.intents = []

    def submit(self, coro):
        # Tests assert on session.sent instead of the wire, so the
        # send coroutine just gets closed (never awaited).
        coro.close()


class CapturingSession(GameSession):
    """GameSession with send_intent recorded rather than sent."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sent: list = []
        self._real_send_intent = self.send_intent

    def send_intent(self, intent):
        self.sent.append(intent)


@pytest.fixture
def session(tmp_path):
    return CapturingSession(
        network=RecordingNetwork(),
        reader=None,
        writer=None,
        channel=None,
        entity_id=1,
        start_x=5.0,
        start_y=5.0,
        start_z=0.0,
        keymap=KeyMap(),
        speech=None,
        map_data=parse_map(MAP_TEXT),
        sound_registry=SoundRegistry(),
        weapon_registry={},
        default_weapon_id="grenner_p9",
        vehicle_registry={},
    )


def test_st_setrole_dispatches_role_and_target(session):
    session._submit_staff_command("setrole bob moderator")
    assert len(session.sent) == 1
    intent = session.sent[0]
    assert intent.kind == "staff"
    assert intent.data == {"action": "setrole", "target": "bob", "role": "moderator"}


def test_st_setoverride_defaults_to_grant(session):
    session._submit_staff_command("setoverride bob kick")
    assert session.sent[0].data["granted"] is True
    session.sent.clear()
    session._submit_staff_command("setoverride bob kick revoke")
    assert session.sent[0].data["granted"] is False
    session.sent.clear()
    session._submit_staff_command("setoverride bob kick clear")
    assert session.sent[0].data["granted"] is None


def test_spectate_announcement_sets_escape_state(session):
    session.process_message(Announce(kind="staff", text="Spectating bob. Escape to stop."))
    assert session.spectating is True
    session.process_message(Announce(kind="staff", text="Spectating stopped."))
    assert session.spectating is False


def test_escape_stops_spectate_instead_of_quitting(session):
    session._running = True  # run() sets this; the test drives handle_keydown directly
    session.process_message(Announce(kind="staff", text="Spectating bob. Escape to stop."))
    session.handle_keydown(pygame.K_ESCAPE)
    assert session._running is True  # the game stays up
    assert session.sent[0].data == {"action": "spectate", "stop": True}
    assert session.spectating is False


def test_escape_without_spectate_still_quits(session):
    session.handle_keydown(pygame.K_ESCAPE)
    assert session._running is False


# -- delta merging (Phase 3.5: change-tracked deltas) -----------------------


def test_partial_delta_merges_and_drops_removed(session):
    from iron_front.common.protocol import StateDelta

    session.process_message(
        StateDelta(
            entities=[
                {"id": 1, "x": 5.0, "y": 5.0, "z": 0.0, "facing": 0.0, "hp": 100.0, "state": "alive"},
                {"id": 2, "x": 9.0, "y": 5.0, "z": 0.0, "facing": 0.0, "hp": 100.0, "state": "alive"},
            ]
        )
    )
    session.process_message(
        StateDelta(
            entities=[
                {"id": 1, "x": 6.0, "y": 5.0, "z": 0.0, "facing": 90.0, "hp": 100.0, "state": "alive"},
            ],
            removed=[2],
        )
    )
    assert set(session.entities) == {1}
    assert session.entities[1]["x"] == 6.0
    assert session.entities[1]["facing"] == 90.0
