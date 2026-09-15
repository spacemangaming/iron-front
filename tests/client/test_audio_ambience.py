from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from iron_front.client.audio.ambience import sync_ambience
from iron_front.client.audio.engine import SoundCategory
from iron_front.client.audio.pool import SoundPool
from iron_front.common.mapformat import parse_map

SOUNDS_DIR = Path("/sounds")

MAP_TEXT = """\
mapname:t
maxx:60
maxy:60
maxz:10
platform:0:60:0:60:0:grass
amb:0:60:0:60:0:10:wind.ogg:0.4
src:5:5:5:5:0:0:fountain.ogg:0.6
"""


def test_listener_inside_ambience_zone_starts_it():
    pool = SoundPool(MagicMock())
    map_data = parse_map(MAP_TEXT)
    sync_ambience(pool, map_data, 30, 30, 0, SOUNDS_DIR)
    assert pool.active_keys == {"ambience:0"}


def test_ambience_path_is_joined_with_sounds_dir():
    # Regression: sync_ambience used to pass the map's bare filename
    # straight to the audio engine (never joined with sounds_dir, unlike
    # every other sound-playing path in the client) -- FMOD would then
    # look for it relative to the process's cwd and fail with FILE
    # NOTFOUND even when the file genuinely existed in sounds/ (caught
    # live 2026-08-21).
    engine = MagicMock()
    pool = SoundPool(engine)
    map_data = parse_map(MAP_TEXT)
    sync_ambience(pool, map_data, 30, 30, 0, SOUNDS_DIR)
    engine.play.assert_called_once_with(
        str(SOUNDS_DIR / "wind.ogg"),
        SoundCategory.AMBIENCE,
        position=(30, 30, 0),
        loop=True,
        velocity=None,
    )


def test_src_directive_is_not_treated_as_ambience():
    pool = SoundPool(MagicMock())
    map_data = parse_map("mapname:t\nmaxx:10\nmaxy:10\nmaxz:10\nsrc:0:10:0:10:0:10:x.ogg:1.0")
    sync_ambience(pool, map_data, 5, 5, 0, SOUNDS_DIR)
    assert pool.active_keys == set()


def test_listener_outside_all_ambience_zones_plays_nothing():
    pool = SoundPool(MagicMock())
    map_data = parse_map("mapname:t\nmaxx:100\nmaxy:100\nmaxz:10\namb:0:10:0:10:0:10:x.ogg:1.0")
    sync_ambience(pool, map_data, 90, 90, 0, SOUNDS_DIR)
    assert pool.active_keys == set()


def test_leaving_zone_stops_ambience():
    pool = SoundPool(MagicMock())
    map_data = parse_map(MAP_TEXT)
    sync_ambience(pool, map_data, 30, 30, 0, SOUNDS_DIR)
    assert pool.active_keys == {"ambience:0"}

    map_data_no_zone = parse_map("mapname:t\nmaxx:60\nmaxy:60\nmaxz:10\nplatform:0:60:0:60:0:grass")
    sync_ambience(pool, map_data_no_zone, 30, 30, 0, SOUNDS_DIR)
    assert pool.active_keys == set()


def test_does_not_touch_non_ambience_pooled_keys():
    pool = SoundPool(MagicMock())
    pool.update_or_play("entity:1", "x.wav", None, (0, 0, 0))
    map_data = parse_map("mapname:t\nmaxx:10\nmaxy:10\nmaxz:10\nplatform:0:10:0:10:0:grass")
    sync_ambience(pool, map_data, 5, 5, 0, SOUNDS_DIR)
    assert pool.active_keys == {"entity:1"}
