from __future__ import annotations

from pathlib import Path

from iron_front.client.game.awareness import (
    describe_location,
    location_to_speech,
    radar_probe,
)
from iron_front.common import rotation
from iron_front.common.mapformat import parse_map, parse_map_file

REPO_ROOT = Path(__file__).resolve().parents[2]
PROVING_GROUND = REPO_ROOT / "content" / "maps" / "proving_ground.map"

SYNTHETIC_MAP = parse_map(
    "mapname:t\nmaxx:50\nmaxy:50\nmaxz:10\n"
    "platform:0:50:0:50:0:grass\n"
    "platform:20:22:0:50:0:8:wallbrick\n"
    "zone:0:50:0:50:0:10:the field\n"
)


def test_describe_location_reports_facing_and_zone():
    info = describe_location(SYNTHETIC_MAP, 5, 5, 0, facing=rotation.NORTH)
    assert info.facing_name == "north"
    assert info.zone_name == "the field"


def test_describe_location_no_zone_is_none():
    empty_map = parse_map("mapname:t\nmaxx:50\nmaxy:50\nmaxz:10\nplatform:0:50:0:50:0:grass")
    info = describe_location(empty_map, 5, 5, 0, facing=0)
    assert info.zone_name is None


def test_location_to_speech_includes_zone_when_present():
    info = describe_location(SYNTHETIC_MAP, 5, 5, 0, facing=rotation.EAST)
    text = location_to_speech(info)
    assert "facing east" in text
    assert "the field" in text


def test_location_to_speech_omits_zone_clause_when_absent():
    empty_map = parse_map("mapname:t\nmaxx:50\nmaxy:50\nmaxz:10\nplatform:0:50:0:50:0:grass")
    info = describe_location(empty_map, 5, 5, 0, facing=0)
    text = location_to_speech(info)
    assert "in " not in text


def test_radar_probe_hits_wall_and_reports_distance_and_tiletype():
    result = radar_probe(SYNTHETIC_MAP, x=5, y=5, facing=rotation.EAST)
    assert result.hit is True
    assert result.tiletype == "wallbrick"
    assert result.distance == 15  # wall starts at x=20, probe starts at x=5


def test_radar_probe_no_wall_within_range_reports_miss():
    result = radar_probe(SYNTHETIC_MAP, x=5, y=5, facing=rotation.WEST, max_steps=3)
    assert result.hit is False
    assert result.distance == 3


def test_radar_probe_reports_stepped_off_ledge():
    small_map = parse_map("mapname:t\nmaxx:50\nmaxy:50\nmaxz:10\nplatform:0:10:0:10:0:grass")
    result = radar_probe(small_map, x=5, y=5, facing=rotation.EAST, max_steps=10)
    assert result.hit is False
    assert result.stepped_off_ledge is True


def test_radar_probe_no_ledge_when_fully_on_ground():
    result = radar_probe(SYNTHETIC_MAP, x=5, y=5, facing=rotation.EAST, max_steps=5)
    assert result.stepped_off_ledge is False


class TestAgainstProvingGround:
    """Real integration check against the actual shipped map, same
    pattern as tests/common/test_mapformat.py's TestProvingGround."""

    def setup_method(self):
        self.map_data = parse_map_file(str(PROVING_GROUND))

    def test_where_am_i_inside_the_building(self):
        info = describe_location(self.map_data, 45, 45, 2, facing=rotation.NORTH)
        assert info.zone_name == "the storage building"

    def test_radar_hits_building_wall_from_outside(self):
        # standing just south of the building's west wall, facing north --
        # the west wall segment covers x=40 for y in [40,50].
        result = radar_probe(self.map_data, x=40, y=30, facing=rotation.NORTH, max_steps=15)
        assert result.hit is True
        assert result.tiletype == "wallbrick"

    def test_radar_passes_through_the_doorway_gap(self):
        # facing north through the doorway gap (x=45, south wall at y=40
        # has a gap from x=44 to x=46) -- should NOT hit a wall, should
        # instead find the hardwood floor's non-wall platform and run out
        # of steps without a wall.
        result = radar_probe(self.map_data, x=45, y=30, facing=rotation.NORTH, max_steps=8)
        assert result.hit is False
