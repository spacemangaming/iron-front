"""Phase 2.4: ground vehicles -- seats, driving/turning, mounted-weapon
config validation, and blast damage/destruction."""
from __future__ import annotations

from pathlib import Path

import pytest

from iron_front.common.mapformat import parse_map
from iron_front.server.combat.damage import vehicles_in_blast
from iron_front.server.content.loader import ContentRegistry
from iron_front.server.entity import World
from iron_front.server.vehicle import VehicleConfig, VehicleSim, vehicle_config_from_dict

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTENT_DIR = REPO_ROOT / "content"

OPEN_MAP = parse_map(
    """mapname:open
maxx:200
maxy:200
maxz:50
platform:0:200:0:200:0:0:concrete
spawn:5:5:0
"""
)

WALLED_MAP = parse_map(
    """mapname:walled
maxx:200
maxy:200
maxz:50
platform:0:200:0:200:0:0:concrete
platform:0:200:10:11:0:20:wallbrick
spawn:5:5:0
"""
)

WATER_MAP = parse_map(
    """mapname:water
maxx:200
maxy:200
maxz:50
platform:0:200:0:200:0:0:concrete
platform:50:150:50:150:0:0:water
spawn:5:5:0
"""
)


def registry() -> ContentRegistry:
    return ContentRegistry.load(CONTENT_DIR)


BUGGY = VehicleConfig(
    vehicle_id="test_buggy",
    display_name="Test Buggy",
    speed=10.0,
    turn_rate=45.0,
    hp=100.0,
    seats=("driver", "passenger"),
)

ARMED = VehicleConfig(
    vehicle_id="test_armed",
    display_name="Test Armed Vehicle",
    speed=5.0,
    turn_rate=20.0,
    hp=100.0,
    seats=("driver", "gunner"),
    mounted_weapon_id="grenner_p9",
    weapon_seat="gunner",
)

TURRETED = VehicleConfig(
    vehicle_id="test_turreted",
    display_name="Test Turreted Vehicle",
    speed=5.0,
    turn_rate=20.0,
    hp=100.0,
    seats=("driver", "gunner"),
    mounted_weapon_id="grenner_p9",
    weapon_seat="gunner",
    turreted=True,
)

BOAT = VehicleConfig(
    vehicle_id="test_boat",
    display_name="Test Boat",
    speed=8.0,
    turn_rate=25.0,
    hp=100.0,
    seats=("driver",),
    terrain="water",
)


def world(map_data=OPEN_MAP) -> World:
    return World(map_data=map_data)


# --- spawning / seats --------------------------------------------------


def test_spawn_places_the_vehicle_and_sets_full_hp():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    assert (v.x, v.y, v.z) == (5.0, 5.0, 0.0)
    assert v.hp == 100.0
    assert v.occupants == {}


def test_first_empty_seat_follows_config_order():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    assert v.first_empty_seat() == "driver"
    v.occupants["driver"] = 1
    assert v.first_empty_seat() == "passenger"
    v.occupants["passenger"] = 2
    assert v.first_empty_seat() is None


def test_seat_for_finds_the_occupying_entitys_seat():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    v.occupants["driver"] = 7
    assert v.seat_for(7) == "driver"
    assert v.seat_for(999) is None


# --- driving -------------------------------------------------------------


def test_drive_forward_moves_along_facing():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)  # facing 0 = north (+y)
    w = world()
    assert sim.drive(v.vehicle_id, dx=0.0, dy=1.0, world=w) is True
    assert v.y > 5.0
    assert v.x == pytest.approx(5.0)


def test_drive_reverse_moves_backward_slower():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    w = world()
    sim.drive(v.vehicle_id, dx=0.0, dy=-1.0, world=w)
    assert v.y < 5.0
    forward_distance = 5.0 - v.y
    v2 = sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    sim.drive(v2.vehicle_id, dx=0.0, dy=1.0, world=w)
    assert forward_distance < (v2.y - 5.0)  # reverse covers less ground than forward


def test_drive_ignores_pure_lateral_input():
    """A vehicle can't strafe -- only the forward-projected component of
    the intent's dx/dy matters."""
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)  # facing north
    w = world()
    assert sim.drive(v.vehicle_id, dx=1.0, dy=0.0, world=w) is False
    assert (v.x, v.y) == (5.0, 5.0)


def test_drive_is_blocked_by_a_wall():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)  # facing north, wall at y 10-11
    w = world(WALLED_MAP)
    for _ in range(50):
        sim.drive(v.vehicle_id, dx=0.0, dy=1.0, world=w)
    assert v.y < 10.0


def test_drive_unknown_vehicle_is_a_no_op():
    sim = VehicleSim()
    assert sim.drive(999, dx=0.0, dy=1.0, world=world()) is False


def test_destroyed_vehicle_cannot_be_driven():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    v.apply_damage(1000.0)
    assert v.destroyed is True
    assert sim.drive(v.vehicle_id, dx=0.0, dy=1.0, world=world()) is False


def test_drive_syncs_occupant_position():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    w = world()
    driver = w.spawn()
    driver.x, driver.y, driver.z = v.x, v.y, v.z
    v.occupants["driver"] = driver.entity_id

    sim.drive(v.vehicle_id, dx=0.0, dy=1.0, world=w)
    assert (driver.x, driver.y, driver.z) == (v.x, v.y, v.z)


# --- terrain gating (Phase 2.4 Tier 2) --------------------------------------


def test_drive_ground_vehicle_is_blocked_by_water():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 50.0, 45.0, 0.0)  # facing north, water starts at y=50
    w = world(WATER_MAP)
    for _ in range(50):
        sim.drive(v.vehicle_id, dx=0.0, dy=1.0, world=w)
    assert v.y < 50.0


def test_drive_water_vehicle_is_blocked_leaving_water():
    sim = VehicleSim()
    v = sim.spawn(BOAT, 100.0, 55.0, 0.0)  # inside water, facing north
    w = world(WATER_MAP)
    for _ in range(50):
        sim.drive(v.vehicle_id, dx=0.0, dy=-1.0, world=w)  # reverse toward the y=50 edge
    assert v.y >= 50.0


def test_drive_water_vehicle_moves_freely_within_water():
    sim = VehicleSim()
    v = sim.spawn(BOAT, 100.0, 100.0, 0.0)
    w = world(WATER_MAP)
    assert sim.drive(v.vehicle_id, dx=0.0, dy=1.0, world=w) is True
    assert v.y > 100.0


def test_drive_water_vehicle_cannot_enter_from_dry_land():
    sim = VehicleSim()
    v = sim.spawn(BOAT, 5.0, 45.0, 0.0)  # on concrete, water starts at y=50
    w = world(WATER_MAP)
    for _ in range(50):
        sim.drive(v.vehicle_id, dx=0.0, dy=1.0, world=w)
    assert v.y < 50.0


# --- turning ---------------------------------------------------------------


def test_turn_moves_toward_target_facing():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    sim.turn(v.vehicle_id, 90.0, world())
    assert v.facing == pytest.approx(45.0)  # clamped by turn_rate=45


def test_turn_is_clamped_by_turn_rate():
    sim = VehicleSim()
    v = sim.spawn(ARMED, 5.0, 5.0, 0.0)  # turn_rate=20
    sim.turn(v.vehicle_id, 90.0, world())
    assert v.facing == pytest.approx(20.0)


def test_turn_syncs_occupant_facing():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    w = world()
    driver = w.spawn()
    v.occupants["driver"] = driver.entity_id
    sim.turn(v.vehicle_id, 90.0, w)
    assert driver.facing == v.facing


def test_turn_unknown_vehicle_is_a_no_op():
    sim = VehicleSim()
    assert sim.turn(999, 90.0, world()) is False


# --- turrets -------------------------------------------------------------


def test_turn_turret_rotates_independently_of_hull():
    sim = VehicleSim()
    v = sim.spawn(TURRETED, 5.0, 5.0, 0.0)
    sim.turn(v.vehicle_id, 90.0, world())  # hull turns toward 90
    sim.turn_turret(v.vehicle_id, -90.0, world())  # turret turns the opposite way
    assert v.facing == pytest.approx(20.0)  # clamped by turn_rate=20, hull moving toward 90
    assert v.turret_facing == pytest.approx(340.0)  # clamped by turn_rate=20, turret moving toward -90
    assert v.gun_facing == pytest.approx(v.turret_facing)


def test_turn_turret_is_clamped_by_turn_rate():
    sim = VehicleSim()
    v = sim.spawn(TURRETED, 5.0, 5.0, 0.0)  # turn_rate=20
    sim.turn_turret(v.vehicle_id, 90.0, world())
    assert v.turret_facing == pytest.approx(20.0)


def test_turn_turret_is_a_no_op_for_a_non_turreted_vehicle():
    sim = VehicleSim()
    v = sim.spawn(ARMED, 5.0, 5.0, 0.0)
    assert sim.turn_turret(v.vehicle_id, 90.0, world()) is False
    assert v.turret_facing == pytest.approx(0.0)


def test_turn_turret_unknown_vehicle_is_a_no_op():
    sim = VehicleSim()
    assert sim.turn_turret(999, 90.0, world()) is False


def test_turn_turret_syncs_gunner_facing_but_not_driver():
    sim = VehicleSim()
    v = sim.spawn(TURRETED, 5.0, 5.0, 0.0)
    w = world()
    driver = w.spawn()
    gunner = w.spawn()
    v.occupants["driver"] = driver.entity_id
    v.occupants["gunner"] = gunner.entity_id
    sim.turn_turret(v.vehicle_id, 90.0, w)
    assert gunner.facing == pytest.approx(v.turret_facing)
    assert driver.facing == pytest.approx(v.facing)
    assert v.facing == pytest.approx(0.0)  # hull untouched by turret turn


def test_hull_turn_does_not_move_the_turret():
    sim = VehicleSim()
    v = sim.spawn(TURRETED, 5.0, 5.0, 0.0)
    sim.turn(v.vehicle_id, 90.0, world())
    assert v.turret_facing == pytest.approx(0.0)


def test_gun_facing_is_hull_facing_when_not_turreted():
    sim = VehicleSim()
    v = sim.spawn(ARMED, 5.0, 5.0, 0.0)
    sim.turn(v.vehicle_id, 90.0, world())
    assert v.gun_facing == pytest.approx(v.facing)


def test_aim_point_reflects_gun_facing_and_position():
    sim = VehicleSim()
    v = sim.spawn(TURRETED, 5.0, 5.0, 0.0)
    sim.turn_turret(v.vehicle_id, 90.0, world())
    aim = v.aim_point
    assert (aim.x, aim.y, aim.facing) == (v.x, v.y, v.turret_facing)


# --- mounted weapon / config -------------------------------------------


def test_spawn_with_mounted_weapon_creates_a_weapon_state():
    sim = VehicleSim()
    config = registry().weapon("grenner_p9")
    v = sim.spawn(ARMED, 5.0, 5.0, 0.0, mounted_weapon=config)
    assert v.weapon_state is not None
    assert v.weapon_state.config.weapon_id == "grenner_p9"


def test_spawn_without_mounted_weapon_has_no_weapon_state():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    assert v.weapon_state is None


def test_vehicle_config_from_dict_round_trips_the_real_content():
    data = {
        "display_name": "Roskam APC",
        "speed": 9,
        "turn_rate": 20,
        "hp": 220,
        "seats": ["driver", "gunner", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "gunner",
        "turreted": True,
    }
    config = vehicle_config_from_dict(data, "roskam_apc")
    assert config.vehicle_id == "roskam_apc"
    assert config.seats == ("driver", "gunner", "passenger", "passenger")
    assert config.turreted is True


def test_vehicle_config_from_dict_defaults_turreted_to_false():
    data = {
        "display_name": "Voss Scout Buggy",
        "speed": 12,
        "turn_rate": 45,
        "hp": 100,
        "seats": ["driver", "passenger"],
    }
    config = vehicle_config_from_dict(data, "voss_scout_buggy")
    assert config.turreted is False
    assert config.terrain == "ground"


def test_vehicle_config_from_dict_reads_terrain():
    data = {
        "display_name": "Roskam Patrol Boat",
        "speed": 8,
        "turn_rate": 25,
        "hp": 180,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "water",
    }
    config = vehicle_config_from_dict(data, "roskam_patrol_boat")
    assert config.terrain == "water"


# --- damage/destruction ------------------------------------------------


def test_apply_damage_reduces_hp():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    destroyed = v.apply_damage(30.0)
    assert v.hp == 70.0
    assert destroyed is False


def test_apply_damage_reports_destroyed_only_on_the_crossing_hit():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 5.0, 0.0)  # hp=100
    assert v.apply_damage(90.0) is False
    assert v.apply_damage(20.0) is True  # crosses zero this hit
    assert v.apply_damage(20.0) is False  # already destroyed


def test_vehicles_in_blast_damages_a_nearby_vehicle():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 10.0, 10.0, 0.0)
    hits = vehicles_in_blast([v], 10.0, 10.0, 0.0, radius=8.0, min_damage=10.0, max_damage=50.0)
    assert hits and hits[0][0] is v
    assert hits[0][1] == pytest.approx(50.0)  # at the blast center


def test_vehicles_in_blast_ignores_a_vehicle_out_of_radius():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 100.0, 100.0, 0.0)
    hits = vehicles_in_blast([v], 10.0, 10.0, 0.0, radius=8.0, min_damage=10.0, max_damage=50.0)
    assert hits == []


def test_vehicles_in_blast_ignores_an_already_destroyed_vehicle():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 10.0, 10.0, 0.0)
    v.apply_damage(1000.0)
    hits = vehicles_in_blast([v], 10.0, 10.0, 0.0, radius=8.0, min_damage=10.0, max_damage=50.0)
    assert hits == []


def test_vehicles_in_blast_respects_wall_occlusion():
    sim = VehicleSim()
    v = sim.spawn(BUGGY, 5.0, 15.0, 0.0)  # north of the wall at y 10-11
    hits = vehicles_in_blast(
        [v], 5.0, 5.0, 0.0, radius=30.0, min_damage=10.0, max_damage=50.0, map_data=WALLED_MAP
    )
    assert hits == []


def test_states_returns_one_dict_per_vehicle():
    sim = VehicleSim()
    sim.spawn(BUGGY, 5.0, 5.0, 0.0)
    sim.spawn(ARMED, 10.0, 10.0, 0.0)
    states = sim.states()
    assert len(states) == 2
    assert {s["vehicle_type"] for s in states} == {"test_buggy", "test_armed"}


# --- air vehicles (Phase 2.5) -----------------------------------------------

HELI = VehicleConfig(
    vehicle_id="test_heli",
    display_name="Test Helicopter",
    speed=14.0,
    turn_rate=30.0,
    hp=220.0,
    seats=("driver", "gunner"),
    terrain="air",
    min_altitude=4.0,
    max_altitude=45.0,
    climb_rate=7.0,
)

JET = VehicleConfig(
    vehicle_id="test_jet",
    display_name="Test Jet",
    speed=32.0,
    turn_rate=15.0,
    hp=120.0,
    seats=("driver",),
    terrain="air",
    fixed_wing=True,
    min_altitude=8.0,
    max_altitude=60.0,
    climb_rate=9.0,
)

RISE_MAP = parse_map(
    """mapname:rise
maxx:200
maxy:200
maxz:60
platform:0:200:0:200:0:0:concrete
platform:100:200:0:200:0:20:concrete
spawn:5:5:0
"""
)

CLIMB_STEP = HELI.climb_rate * (1 / 20)


def test_airborne_threshold():
    sim = VehicleSim()
    v = sim.spawn(HELI, 5.0, 5.0, 0.0)
    assert not v.airborne
    v.z = 4.0
    assert v.airborne
    ground = sim.spawn(BUGGY, 9.0, 9.0, 0.0)
    ground.z = 30.0
    assert not ground.airborne  # a ground vehicle is never airborne


def test_heli_climb_and_descend_move_at_climb_rate():
    sim = VehicleSim()
    v = sim.spawn(HELI, 5.0, 5.0, 0.0)
    assert sim.drive(v.vehicle_id, 0.0, 0.0, world(), dz=1.0) is True
    assert v.z == pytest.approx(CLIMB_STEP)
    z_after_climb = v.z
    assert sim.drive(v.vehicle_id, 0.0, 0.0, world(), dz=-1.0) is True
    assert v.z == pytest.approx(z_after_climb - CLIMB_STEP)


def test_heli_climb_stops_at_ceiling():
    sim = VehicleSim()
    v = sim.spawn(HELI, 5.0, 5.0, 0.0)
    v.z = HELI.max_altitude
    assert sim.drive(v.vehicle_id, 0.0, 0.0, world(), dz=1.0) is False
    assert v.z == HELI.max_altitude


def test_descending_below_wheels_off_touches_down():
    sim = VehicleSim()
    v = sim.spawn(HELI, 5.0, 5.0, 0.0)
    v.z = 5.0  # airborne: above min_altitude 4
    while v.airborne:
        sim.drive(v.vehicle_id, 0.0, 0.0, world(), dz=-1.0)
    # Snaps all the way to the surface -- no hover band between the
    # wheels-off line and the ground; "landed" and "parked" match.
    assert v.z == pytest.approx(0.0)
    assert not v.airborne


def test_takeoff_and_landing_emit_events():
    sim = VehicleSim()
    v = sim.spawn(HELI, 5.0, 5.0, 0.0)
    sim.drive(v.vehicle_id, 0.0, 0.0, world(), dz=1.0)
    assert sim.drain_events() == []
    while not v.airborne:
        sim.drive(v.vehicle_id, 0.0, 0.0, world(), dz=1.0)
    (took_off,) = sim.drain_events()
    assert took_off["type"] == "took_off"
    assert took_off["vehicle_id"] == v.vehicle_id
    assert (took_off["x"], took_off["y"], took_off["z"]) == (v.x, v.y, v.z)
    while v.airborne:
        sim.drive(v.vehicle_id, 0.0, 0.0, world(), dz=-1.0)
    (landed,) = sim.drain_events()
    assert landed["type"] == "landed"


def test_air_has_no_reverse():
    sim = VehicleSim()
    v = sim.spawn(HELI, 5.0, 5.0, 20.0)
    assert sim.drive(v.vehicle_id, 0.0, -1.0, world()) is False
    assert (v.x, v.y) == (5.0, 5.0)


def test_heli_airborne_throttle_still_moves_it():
    # Hover-capable: forward throttle works in flight (only fixed-wing
    # hand forward motion to the per-tick step).
    sim = VehicleSim()
    v = sim.spawn(HELI, 5.0, 5.0, 20.0)
    assert sim.drive(v.vehicle_id, 0.0, 1.0, world()) is True
    assert v.y == pytest.approx(5.0 + HELI.speed * (1 / 20))
    assert v.z == 20.0


def test_fixed_wing_grounded_rolls_and_climbs():
    sim = VehicleSim()
    v = sim.spawn(JET, 5.0, 5.0, 0.0)
    assert sim.drive(v.vehicle_id, 0.0, 1.0, world()) is True  # ground roll
    assert v.y == pytest.approx(5.0 + JET.speed * (1 / 20))
    assert not v.airborne
    start_z = v.z
    sim.drive(v.vehicle_id, 0.0, 0.0, world(), dz=1.0)  # rotate
    assert v.z == pytest.approx(start_z + JET.climb_rate * (1 / 20))


def test_fixed_wing_airborne_ignores_throttle():
    # In flight, step() owns forward motion at exactly config.speed --
    # honoring throttle here too would double-dip past it.
    sim = VehicleSim()
    v = sim.spawn(JET, 5.0, 5.0, 20.0)
    assert sim.drive(v.vehicle_id, 0.0, 1.0, world()) is False
    assert (v.x, v.y) == (5.0, 5.0)


def test_fixed_wing_airborne_auto_advances_each_tick():
    sim = VehicleSim()
    v = sim.spawn(JET, 5.0, 5.0, 20.0)
    v.facing = 90.0  # face east (set directly: turn() is rate-clamped per call)
    sim.step(1 / 20, world())
    assert v.x == pytest.approx(5.0 + JET.speed / 20)
    assert v.y == pytest.approx(5.0)  # facing 90 = east: no northward drift


def test_fixed_wing_grounded_does_not_auto_advance():
    sim = VehicleSim()
    v = sim.spawn(JET, 5.0, 5.0, 0.0)
    sim.step(1 / 20, world())
    assert (v.x, v.y) == (5.0, 5.0)


def test_step_ignores_hover_capable_and_destroyed_vehicles():
    sim = VehicleSim()
    heli = sim.spawn(HELI, 5.0, 5.0, 20.0)
    jet = sim.spawn(JET, 50.0, 50.0, 20.0)
    jet.apply_damage(1000.0)
    sim.step(1 / 20, world())
    assert (heli.x, heli.y) == (5.0, 5.0)
    assert (jet.x, jet.y) == (50.0, 50.0)


def test_air_path_blocked_by_wall_at_altitude():
    sim = VehicleSim()
    v = sim.spawn(HELI, 5.0, 9.5, 15.0)  # wall spans y 10-11, z 0-20
    v.facing = 0.0  # north (set directly: turn() is rate-clamped per call)
    assert sim.drive(v.vehicle_id, 0.0, 1.0, world(WALLED_MAP)) is False
    assert v.y == 9.5
    # But the same wall is passable above its top.
    v.z = 25.0
    assert sim.drive(v.vehicle_id, 0.0, 1.0, world(WALLED_MAP)) is True


def test_air_path_blocked_by_rising_terrain():
    sim = VehicleSim()
    v = sim.spawn(HELI, 99.5, 100.0, 10.0)
    v.facing = 90.0  # east, toward the 20-high mesa (set directly; see above)
    assert sim.drive(v.vehicle_id, 1.0, 0.0, world(RISE_MAP)) is False
    assert v.x == 99.5


def test_occupied_air_vehicle_moves_its_crew_through_climb():
    sim = VehicleSim()
    v = sim.spawn(HELI, 5.0, 5.0, 0.0)
    w = world()
    pilot = w.spawn()
    v.occupants["driver"] = pilot.entity_id
    sim.drive(v.vehicle_id, 0.0, 0.0, w, dz=1.0)
    assert pilot.z == pytest.approx(CLIMB_STEP)


def test_air_configs_round_trip_through_the_real_roster():
    roster = registry()
    heli = roster.vehicle("voss_attack_helicopter")
    assert heli.terrain == "air"
    assert heli.fixed_wing is False
    assert (heli.min_altitude, heli.max_altitude, heli.climb_rate) == (4.0, 45.0, 7.0)
    assert heli.mounted_weapon_id == "roskam_m240"
    jet = roster.vehicle("ostmark_attack_jet")
    assert jet.terrain == "air"
    assert jet.fixed_wing is True
    assert (jet.min_altitude, jet.max_altitude, jet.climb_rate) == (8.0, 60.0, 9.0)
    assert jet.turreted is False  # fixed forward gun: strafing runs
    assert jet.weapon_seat == "driver"
