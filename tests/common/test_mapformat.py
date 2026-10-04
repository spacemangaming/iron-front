from __future__ import annotations

from pathlib import Path

import pytest

from iron_front.common.mapformat import MapParseError, parse_map, parse_map_file

REPO_ROOT = Path(__file__).resolve().parents[2]
REFERENCE_MAPS_DIR = REPO_ROOT / "references" / "zero_hour_assault_src" / "server" / "maps"
PROVING_GROUND = REPO_ROOT / "content" / "maps" / "proving_ground.map"


def test_basic_metadata():
    data = parse_map(
        "mapname:test\ndescription:A test arena.\nstyle:Infantry\n"
        "maxx:100\nmaxy:200\nmaxz:30\n"
    )
    assert data.name == "test"
    assert data.description == "A test arena."
    assert data.style == "Infantry"
    assert data.maxx == 100
    assert data.maxy == 200
    assert data.maxz == 30


def test_comments_and_blank_lines_ignored():
    data = parse_map("// a comment\nmapname:test\n\n\nmaxx:10\n")
    assert data.name == "test"
    assert data.maxx == 10


def test_platform_short_form_single_z():
    data = parse_map("platform:0:25:0:25:0:tile")
    assert len(data.platforms) == 1
    p = data.platforms[0]
    assert p.tiletype == "tile"
    assert p.bounds.minz == 0
    assert p.bounds.maxz == 0


def test_platform_full_form():
    data = parse_map("platform:0:500:0:500:0:0:concrete")
    p = data.platforms[0]
    assert p.bounds == data.platforms[0].bounds
    assert p.tiletype == "concrete"


def test_wall_tiletype_detected():
    data = parse_map("platform:0:10:0:10:0:10:wallbrick")
    assert data.platforms[0].is_wall
    data2 = parse_map("platform:0:10:0:10:0:10:grass2")
    assert not data2.platforms[0].is_wall


def test_staircase():
    data = parse_map("staircase:150:150:150:150:0:15:metal:y:0")
    s = data.staircases[0]
    assert s.tiletype == "metal"
    assert s.axis == "y"
    assert s.reverse is False


def test_door():
    data = parse_map("door:0:1:0:1:0:1:10:20:0:2.5:open.ogg:close.ogg")
    d = data.doors[0]
    assert (d.dest_x, d.dest_y, d.dest_z) == (10, 20, 0)
    assert d.speed == 2.5
    assert d.open_sound == "open.ogg"
    assert d.close_sound == "close.ogg"


def test_src_is_positional_amb_is_not():
    data = parse_map(
        "src:0:500:0:500:0:500:nbmambience2.ogg:0.8\namb:0:10:0:10:0:10:birds2.ogg:0.5"
    )
    assert data.sounds[0].positional is True
    assert data.sounds[0].volume == pytest.approx(0.8)
    assert data.sounds[1].positional is False


def test_zone_name_with_colons_preserved():
    data = parse_map("zone:0:50:0:50:0:50:zone alfa")
    assert data.zones[0].name == "zone alfa"


def test_sign_message():
    data = parse_map("sign:1:2:3:Welcome to the base!")
    s = data.signs[0]
    assert (s.x, s.y, s.z) == (1, 2, 3)
    assert s.message == "Welcome to the base!"


def test_spawn():
    data = parse_map("spawn:5:5:0\nspawn:90:90:0")
    assert len(data.spawns) == 2
    assert (data.spawns[0].x, data.spawns[0].y, data.spawns[0].z) == (5, 5, 0)


def test_vehicle_spawn():
    data = parse_map("vehicle:10:20:0:voss_scout_buggy")
    assert len(data.vehicle_spawns) == 1
    v = data.vehicle_spawns[0]
    assert (v.x, v.y, v.z) == (10, 20, 0)
    assert v.vehicle_id == "voss_scout_buggy"


def test_multiple_vehicle_spawns():
    data = parse_map("vehicle:10:20:0:voss_scout_buggy\nvehicle:30:40:0:roskam_apc")
    assert [v.vehicle_id for v in data.vehicle_spawns] == ["voss_scout_buggy", "roskam_apc"]


def test_unknown_directive_is_skipped_not_fatal():
    data = parse_map("mapname:ok\nfrobnicate:1:2:3\nreverb:0:1:0:1:0:1:1.1:1.1")
    assert data.name == "ok"
    assert data.skipped_directives == ["frobnicate", "reverb"]


def test_malformed_directive_raises_with_line_number():
    with pytest.raises(MapParseError, match="line 2"):
        parse_map("mapname:ok\nplatform:not:enough")


def test_platform_at_returns_topmost():
    data = parse_map(
        "platform:0:10:0:10:0:0:grass\nplatform:0:10:0:10:5:5:roof"
    )
    top = data.platform_at(5, 5)
    assert top.tiletype == "roof"


def test_platform_at_tie_break_prefers_later_authored():
    data = parse_map(
        "platform:0:10:0:10:0:0:grass\nplatform:0:10:0:10:0:0:hardwood"
    )
    assert data.platform_at(5, 5).tiletype == "hardwood"


def test_platform_at_outside_bounds_returns_none():
    data = parse_map("platform:0:10:0:10:0:0:grass")
    assert data.platform_at(50, 50) is None


def test_is_blocked_true_for_wall_false_for_floor():
    data = parse_map(
        "platform:0:10:0:10:0:0:grass\nplatform:5:6:5:6:0:5:wallbrick"
    )
    assert data.is_blocked(5.5, 5.5, 2) is True
    assert data.is_blocked(1, 1, 0) is False


def test_zone_at_prefers_smaller_nested_zone():
    data = parse_map(
        "zone:0:500:0:500:0:500:outer zone\nzone:120:150:120:150:0:10:inner zone"
    )
    z = data.zone_at(130, 130, 5)
    assert z.name == "inner zone"


def test_zone_at_none_when_outside_all_zones():
    data = parse_map("zone:0:10:0:10:0:10:only zone")
    assert data.zone_at(50, 50, 50) is None


@pytest.mark.skipif(not REFERENCE_MAPS_DIR.exists(), reason="reference tree not present")
@pytest.mark.parametrize(
    "filename", ["testmap.map", "zombie.map", "combo.map", "warzone.map"]
)
def test_parses_real_reference_maps_without_error(filename):
    path = REFERENCE_MAPS_DIR / filename
    if not path.exists():
        pytest.skip(f"{filename} not in reference tree")
    data = parse_map(path.read_text(encoding="utf-8", errors="replace"))
    assert data.name  # every real map declares mapname


@pytest.fixture(scope="module")
def proving_ground_data():
    return parse_map_file(str(PROVING_GROUND))


class TestProvingGround:
    """Regression coverage for content/maps/proving_ground.map (1.2)."""

    @pytest.fixture
    def data(self, proving_ground_data):
        return proving_ground_data

    def test_has_two_spawns(self, data):
        assert len(data.spawns) == 2

    def test_has_two_surface_types(self, data):
        assert data.platform_at(10, 10).tiletype == "grass"
        assert data.platform_at(30, 30).tiletype == "concrete"

    def test_building_interior_is_hardwood(self, data):
        assert data.platform_at(45, 45).tiletype == "hardwood"

    def test_building_walls_block(self, data):
        assert data.is_blocked(40, 45, 2) is True

    def test_doorway_gap_is_walkable(self, data):
        assert data.is_blocked(45, 40, 2) is False

    def test_has_ambience_zone(self, data):
        assert any(not s.positional for s in data.sounds)

    def test_no_skipped_directives(self, data):
        assert data.skipped_directives == []


@pytest.mark.parametrize(
    ("filename", "name", "minimum_spawns"),
    [
        ("river_crossing.map", "River Crossing", 4),
        ("old_quarter.map", "Old Quarter", 4),
        ("storm_archipelago.map", "Storm Archipelago", 6),
    ],
)
def test_production_maps_have_navigation_and_audio(filename, name, minimum_spawns):
    data = parse_map_file(str(PROVING_GROUND.parent / filename))
    assert data.name == name
    assert data.description
    assert data.style
    assert len(data.spawns) >= minimum_spawns
    assert len(data.zones) >= 5
    assert data.sounds
    assert data.skipped_directives == []
    for spawn in data.spawns:
        surface = data.platform_at(spawn.x, spawn.y)
        assert surface is not None and not surface.is_wall


def test_river_crossing_has_two_bridges_and_water_routes():
    data = parse_map_file(str(PROVING_GROUND.parent / "river_crossing.map"))
    assert data.platform_at(160, 55).tiletype == "bridge"
    assert data.platform_at(160, 181).tiletype == "bridge"
    assert data.platform_at(160, 92).tiletype == "deepwater"
    assert data.platform_at(160, 120).tiletype == "water"


def test_old_quarter_buildings_and_market_create_collision_lanes():
    data = parse_map_file(str(PROVING_GROUND.parent / "old_quarter.map"))
    assert data.platform_at(90, 90).tiletype == "cement"
    assert data.is_blocked(42, 130, 2)
    assert not data.is_blocked(67, 135, 2)


def test_storm_archipelago_separates_islands_from_open_ocean():
    data = parse_map_file(str(PROVING_GROUND.parent / "storm_archipelago.map"))
    assert data.platform_at(82, 64).tiletype == "concrete"
    assert data.platform_at(328, 214).tiletype == "deepwater"
    assert data.platform_at(310, 330).tiletype == "concrete"
