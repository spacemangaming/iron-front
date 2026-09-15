from __future__ import annotations

from dataclasses import dataclass

from iron_front.common.chat import (
    CHAT_CHANNELS,
    DEFAULT_CHANNEL,
    LANGUAGE_CHANNELS,
    LOCAL_CHAT_RANGE_METERS,
    ChatVerbosity,
    recipients_for_map_chat,
    resolve_channel,
)


def test_default_channel_is_english():
    assert DEFAULT_CHANNEL == "en"
    assert LANGUAGE_CHANNELS[DEFAULT_CHANNEL] == "English"


def test_resolve_channel_by_code():
    assert resolve_channel("es") == "es"


def test_resolve_channel_by_code_is_case_insensitive():
    assert resolve_channel("ES") == "es"


def test_resolve_channel_by_display_name():
    assert resolve_channel("Spanish") == "es"
    assert resolve_channel("spanish") == "es"


def test_resolve_channel_rejects_unknown():
    assert resolve_channel("klingon") is None


def test_resolve_channel_rejects_empty():
    assert resolve_channel("") is None
    assert resolve_channel(None) is None


def test_many_language_channels_available():
    # The point of this feature is "lots of language channels" -- guard
    # against someone trimming the roster back down to a handful.
    assert len(LANGUAGE_CHANNELS) >= 15


@dataclass
class _Point:
    x: float
    y: float


def test_recipients_for_map_chat_includes_sender():
    entities = {1: _Point(0.0, 0.0)}
    assert recipients_for_map_chat(entities, sender_id=1) == [1]


def test_recipients_for_map_chat_includes_nearby_and_excludes_far():
    entities = {
        1: _Point(0.0, 0.0),
        2: _Point(50.0, 0.0),  # within 100m
        3: _Point(500.0, 0.0),  # far out of range
    }
    recipients = set(recipients_for_map_chat(entities, sender_id=1))
    assert recipients == {1, 2}


def test_recipients_for_map_chat_boundary_is_inclusive():
    entities = {1: _Point(0.0, 0.0), 2: _Point(LOCAL_CHAT_RANGE_METERS, 0.0)}
    assert set(recipients_for_map_chat(entities, sender_id=1)) == {1, 2}


def test_recipients_for_map_chat_unknown_sender_returns_empty():
    entities = {1: _Point(0.0, 0.0)}
    assert recipients_for_map_chat(entities, sender_id=999) == []


# --- per-channel verbosity (Phase 4.6) -----------------------------------------


def test_all_streams_start_audible():
    verbosity = ChatVerbosity()
    for stream, _label in CHAT_CHANNELS:
        assert verbosity.hears(stream) is True


def test_toggle_flips_and_reports_the_new_state():
    verbosity = ChatVerbosity()
    assert verbosity.toggle("map") is False
    assert verbosity.hears("map") is False
    assert verbosity.toggle("map") is True


def test_unknown_streams_default_to_audible():
    assert ChatVerbosity().hears("morse_code") is True


def test_save_and_load_round_trip(tmp_path):
    import json

    path = tmp_path / "chat.json"
    verbosity = ChatVerbosity()
    verbosity.toggle("global")
    verbosity.toggle("kill_feed")
    verbosity.save(path)
    data = json.loads(path.read_text())
    assert data["global"] is False and data["kill_feed"] is False

    loaded = ChatVerbosity.load(path)
    assert loaded.hears("global") is False
    assert loaded.hears("map") is True


def test_load_with_a_broken_or_missing_file_returns_defaults(tmp_path):
    assert ChatVerbosity.load(tmp_path / "missing.json").hears("global") is True
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    assert ChatVerbosity.load(broken).hears("global") is True
    hostile = tmp_path / "hostile.json"
    hostile.write_text('{"global": "yes", "map": null}')
    loaded = ChatVerbosity.load(hostile)
    assert loaded.hears("global") is True  # non-bool ignored
    assert loaded.hears("map") is True


def test_save_to_an_unwritable_path_does_not_raise(tmp_path):
    verbosity = ChatVerbosity()
    verbosity.save(tmp_path / "no_dir" )
    (tmp_path / "blocked").write_text("")
    verbosity.save(tmp_path / "blocked" / "sub" / "chat.json")  # parent is a file
