"""i18n string-table tests (Phase 4.7) -- the .lng format ported from
ZHA's utils/translation.py, with its abort-on-first-bad-line fixed."""
from __future__ import annotations

from iron_front.common.i18n import IDENTITY, LanguageTable


def make_table(content: str, lang: str = "de") -> tuple[LanguageTable, list[str]]:
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"{lang}.lng"
        path.write_text(content, encoding="utf-8")
        return LanguageTable.load(path)


def test_exact_match_is_case_insensitive_on_the_source():
    table, errors = make_table("Reload.=Nachladen.\n")
    assert errors == []
    assert table.translate("reload.") == "Nachladen."
    assert table.translate("RELOAD.") == "Nachladen."


def test_a_miss_returns_the_input_unchanged():
    table, _errors = make_table("Reload.=Nachladen.\n")
    assert table.translate("Reloading.") == "Reloading."


def test_sub_entries_replace_fragments_inside_templated_strings():
    table, errors = make_table("o'clock=Uhr=substr\n")
    assert errors == []
    assert table.translate("bob, 12 o'clock, 20 meters") == "bob, 12 Uhr, 20 meters"


def test_an_exact_hit_wins_over_fragment_replacement():
    table, _errors = make_table("o'clock=Uhr=substr\no'clock=Uhr\n")
    assert table.translate("o'clock") == "Uhr"
    # and the substr rule still runs for strings that merely contain it
    assert table.translate("3 o'clock") == "3 Uhr"


def test_identity_table_never_translates():
    assert IDENTITY.translate("Reload.") == "Reload."
    assert IDENTITY.substrings == ()


def test_empty_input_is_returned_untouched():
    table, _errors = make_table("x=y\n")
    assert table.translate("") == ""


def test_malformed_lines_are_skipped_not_fatal():
    # ZHA returned the untranslated input for the WHOLE file the moment
    # it hit a bad line -- one typo silenced an entire language.
    table, errors = make_table(
        "Reload.=Nachladen.\n"
        "this line has no equals\n"
        "bad=flag=substrish\n"
        "=orphan\n"
        "Switch weapon.=Waffe wechseln.\n"
    )
    assert len(errors) == 3
    assert table.translate("reload.") == "Nachladen."
    assert table.translate("switch weapon.") == "Waffe wechseln."


def test_unknown_flag_is_reported_and_skipped():
    table, errors = make_table("a=b=cached\n")
    assert any("unknown flag 'cached'" in e for e in errors)
    assert table.substrings == ()


def test_duplicate_exact_entries_are_reported_last_wins():
    table, errors = make_table("hp=Leben\nhp=Gesundheit\n")
    assert any("duplicate entry" in e for e in errors)
    assert table.translate("hp") == "Gesundheit"


def test_comments_and_blank_lines_are_ignored():
    table, errors = make_table("# a comment\n\n   \nReload.=Nachladen.\n")
    assert errors == []
    assert table.translate("reload.") == "Nachladen."


def test_translations_survive_unicode_round_trip():
    table, errors = make_table("Promoted to=befördert zu=substr\n")
    assert errors == []
    assert table.translate("Promoted to Sergeant.") == "befördert zu Sergeant."


def test_hits_are_cached_and_misses_are_not():
    table, _errors = make_table("hp=Leben\n")
    table.translate("hp")
    assert "hp" in table._cache
    table.translate("no such string")
    assert "no such string" not in table._cache


def test_a_missing_file_is_the_identity_with_no_errors(tmp_path):
    table, errors = LanguageTable.load(tmp_path / "Klingon.lng")
    assert errors == []
    assert table.translate("anything") == "anything"


def test_client_speak_choke_point_translates_announces():
    """The architecture test: a server Announce spoken through the
    session comes out translated -- the server never learns about
    languages."""
    from unittest.mock import MagicMock

    import pygame

    from iron_front.client.game.session import GameSession
    from iron_front.client.ui.keymap import KeyMap
    from iron_front.common.mapformat import parse_map
    from iron_front.common.protocol import Announce

    map_data = parse_map(
        "mapname:t\nmaxx:60\nmaxy:60\nmaxz:10\n"
        "platform:0:60:0:60:0:grass\nzone:0:60:0:60:0:10:the field\n"
    )
    table, _ = make_table(
        "You are not in a squad.=Du bist nicht in einem Trupp.\n"
        "No loadouts available.=Keine Ausrüstung verfügbar.\n"
    )
    session = GameSession(
        network=MagicMock(),
        reader=MagicMock(),
        writer=MagicMock(),
        channel=MagicMock(),
        entity_id=1,
        start_x=5.0,
        start_y=5.0,
        start_z=0.0,
        keymap=KeyMap(),
        speech=MagicMock(),
        map_data=map_data,
        language_table=table,
    )
    session.process_message(Announce(kind="squad", text="You are not in a squad."))
    spoken = session.speech.output.call_args[0][0]
    assert spoken == "Du bist nicht in einem Trupp."

    # And the client's own UI strings route through the same table
    # (same case-insensitive exact match as server strings).

    session.handle_keydown(pygame.K_l)
    assert session.speech.output.call_args[0][0] == "Keine Ausrüstung verfügbar."
