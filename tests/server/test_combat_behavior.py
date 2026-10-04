"""Phase 2.2: behavior classes, projectiles, blasts and deployables."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from iron_front.common.mapformat import parse_map, parse_map_file
from iron_front.common.protocol import Announce
from iron_front.server.combat.behavior import WeaponBehavior, behavior_for, is_throwable
from iron_front.server.combat.damage import blast_damage_at, entities_in_blast
from iron_front.server.combat.projectile import DeployableSim, ProjectileSim
from iron_front.server.combat.weapon import WeaponState, weapon_config_from_dict
from iron_front.server.content.loader import ContentRegistry
from iron_front.server.entity import Entity, EntityState
from iron_front.server.inventory import Inventory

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


def registry() -> ContentRegistry:
    return ContentRegistry.load(CONTENT_DIR)


def shooter_at(x: float, y: float, facing: float = 0.0, entity_id: int = 1) -> Entity:
    return Entity(entity_id=entity_id, x=x, y=y, z=0.0, facing=facing)


# --- behavior selection ----------------------------------------------------


def test_shipped_weapons_select_their_declared_behavior():
    weapons = registry().weapons
    assert behavior_for(weapons["grenner_p9"]) is WeaponBehavior.HITSCAN
    assert behavior_for(weapons["falken_combat_knife"]) is WeaponBehavior.MELEE
    assert behavior_for(weapons["ostmark_m67_frag"]) is WeaponBehavior.EXPLOSIVE
    assert behavior_for(weapons["draeger_rpg7"]) is WeaponBehavior.EXPLOSIVE
    assert behavior_for(weapons["kovar_claymore"]) is WeaponBehavior.DEPLOYABLE


def test_behavior_is_inferred_for_configs_without_the_field():
    """ZHA's files predate the field: bullet true = gun, false = melee."""
    gun = weapon_config_from_dict(
        {
            "bullet": True,
            "fire_interval": 120,
            "auto": True,
            "range": 50,
            "min_damage": 5,
            "max_damage": 10,
            "spread": 3,
        },
        "m4",
    )
    blade = weapon_config_from_dict({**_as_dict(gun), "bullet": False}, "knife")
    assert behavior_for(gun) is WeaponBehavior.HITSCAN
    assert behavior_for(blade) is WeaponBehavior.MELEE


def _as_dict(config) -> dict:
    return {
        "bullet": config.bullet,
        "fire_interval": config.fire_interval,
        "auto": config.auto,
        "range": config.range,
        "min_damage": config.min_damage,
        "max_damage": config.max_damage,
        "spread": config.spread,
    }


def test_thrown_weapons_are_reported_as_throwable():
    weapons = registry().weapons
    assert is_throwable(weapons["falken_combat_knife"])
    assert not is_throwable(weapons["grenner_p9"])


# --- blast falloff ---------------------------------------------------------


def test_blast_damage_falls_off_to_the_edge():
    assert blast_damage_at(0, 10, 20, 100) == 100
    assert blast_damage_at(10, 10, 20, 100) == 20
    assert blast_damage_at(5, 10, 20, 100) == 60
    assert blast_damage_at(11, 10, 20, 100) == 0


def test_blast_hits_everyone_in_range_but_not_beyond():
    near = Entity(entity_id=2, x=1, y=0)
    far = Entity(entity_id=3, x=50, y=0)
    hits = entities_in_blast([near, far], 0, 0, 0, 8, 20, 100)
    assert [e.entity_id for e, _ in hits] == [2]


def test_dead_entities_are_not_damaged_again():
    corpse = Entity(entity_id=2, x=1, y=0, state=EntityState.DEAD)
    assert entities_in_blast([corpse], 0, 0, 0, 8, 20, 100) == []


def test_walls_block_a_blast():
    """Cover is the counterplay to explosives -- and a blast reaching
    through a building is something no audio cue could explain."""
    sheltered = Entity(entity_id=2, x=5, y=20)
    hits = entities_in_blast([sheltered], 5, 5, 0, 30, 10, 100, WALLED_MAP)
    assert hits == []
    assert entities_in_blast([sheltered], 5, 5, 0, 30, 10, 100) != []


# --- projectiles -----------------------------------------------------------


def test_projectile_travels_at_its_configured_speed():
    config = registry().weapon("draeger_rpg7")
    sim = ProjectileSim()
    projectile = sim.spawn(shooter_at(5, 5, facing=0), config)  # facing north = +y

    sim.step([], OPEN_MAP, dt=0.5)
    assert projectile.y == pytest.approx(5 + config.projectile_speed * 0.5, abs=0.5)


def test_projectile_direct_hit_damages_the_target():
    config = registry().weapon("draeger_rpg7")
    sim = ProjectileSim()
    target = Entity(entity_id=2, x=5, y=15)
    sim.spawn(shooter_at(5, 5, facing=0), config)

    outcomes = []
    for _ in range(20):
        outcomes += sim.step([target], OPEN_MAP, dt=0.05)
        if outcomes:
            break

    assert outcomes, "projectile never reached the target"
    assert outcomes[0].kind == "detonated"  # rocket blasts on impact
    assert target.entity_id in [e.entity_id for e, _ in outcomes[0].hits]


def test_projectile_stops_at_a_wall_and_detonates_there():
    config = registry().weapon("draeger_rpg7")
    sim = ProjectileSim()
    sim.spawn(shooter_at(5, 5, facing=0), config)

    outcomes = []
    for _ in range(40):
        outcomes += sim.step([], WALLED_MAP, dt=0.05)
        if outcomes:
            break

    assert outcomes and outcomes[0].kind == "detonated"
    assert outcomes[0].y <= 12, "detonated past the wall"


def test_projectile_expires_at_the_end_of_its_range():
    config = weapon_config_from_dict(
        {
            "bullet": False,
            "fire_interval": 500,
            "auto": False,
            "range": 5,
            "min_damage": 10,
            "max_damage": 20,
            "spread": 0,
            "projectile_speed": 10,
        },
        "test_dart",
    )
    sim = ProjectileSim()
    sim.spawn(shooter_at(5, 5, facing=0), config)

    outcomes = []
    for _ in range(20):
        outcomes += sim.step([], OPEN_MAP, dt=0.1)
        if outcomes:
            break

    assert outcomes and outcomes[0].kind == "expired"


def test_a_grenade_lands_and_keeps_ticking_before_it_detonates():
    """The fuse, not the impact, is what sets a grenade off -- landing
    just stops it moving, which is what makes it audible on the ground."""
    config = registry().weapon("ostmark_m67_frag")
    sim = ProjectileSim()
    projectile = sim.spawn(shooter_at(5, 5, facing=0), config)

    # 18 u/s over a 25-unit range: it lands at ~1.4s, well before the
    # 2.5s fuse.
    for _ in range(14):
        assert sim.step([], OPEN_MAP, dt=0.1) == []
    assert projectile.stopped
    landed_at = (projectile.x, projectile.y)

    outcomes = []
    for _ in range(30):
        outcomes += sim.step([], OPEN_MAP, dt=0.1)
        if outcomes:
            break

    assert outcomes and outcomes[0].kind == "detonated"
    assert (outcomes[0].x, outcomes[0].y) == landed_at


def test_thrown_weapon_uses_its_thrown_stats():
    """A thrown knife flies further and hits harder than its melee swing."""
    config = registry().weapon("falken_combat_knife")
    sim = ProjectileSim()
    projectile = sim.spawn(shooter_at(5, 5, facing=0), config, thrown=True)

    assert projectile.range_remaining == config.thrown["range"]
    assert projectile.max_damage == config.thrown["max_damage"]
    # ZHA's speedtime is ms per unit step; 37ms/unit -> ~27 units/second.
    assert projectile.speed == pytest.approx(1000 / 37, abs=0.1)


def test_a_projectile_ignores_the_entity_that_fired_it():
    config = registry().weapon("draeger_rpg7")
    sim = ProjectileSim()
    shooter = shooter_at(5, 5, facing=0)
    sim.spawn(shooter, config)

    # One tiny step keeps it inside DIRECT_HIT_RADIUS of the shooter.
    assert sim.step([shooter], OPEN_MAP, dt=0.01) == []


def test_a_fast_projectile_cannot_tunnel_through_a_wall():
    """A 45 u/s rocket crosses 2.25 units per tick; without substepping it
    would step straight over a 1-unit-thick wall."""
    config = registry().weapon("draeger_rpg7")
    sim = ProjectileSim()
    sim.spawn(shooter_at(5, 5, facing=0), config)

    outcomes = []
    for _ in range(10):
        outcomes += sim.step([], WALLED_MAP, dt=0.05)
        if outcomes:
            break
    assert outcomes and outcomes[0].y <= 12


# --- guided missiles --------------------------------------------------------


def test_guided_projectile_locks_the_nearest_target_in_its_cone():
    config = registry().weapon("draeger_fgm9")
    assert config.guided is True
    sim = ProjectileSim()
    target = Entity(entity_id=2, x=5, y=25, z=0)  # dead ahead, well inside range/cone
    projectile = sim.spawn(shooter_at(5, 5, facing=0), config)

    sim.step([target], OPEN_MAP, dt=0.05)
    assert projectile.locked_target_id == target.entity_id


def test_guided_projectile_ignores_a_target_outside_its_cone():
    config = registry().weapon("draeger_fgm9")
    sim = ProjectileSim()
    # Directly behind the shooter (facing north) -- well outside a
    # 25-degree cone.
    target = Entity(entity_id=2, x=5, y=-15, z=0)
    projectile = sim.spawn(shooter_at(5, 5, facing=0), config)

    sim.step([target], OPEN_MAP, dt=0.05)
    assert projectile.locked_target_id is None


def test_guided_projectile_curves_toward_an_off_axis_target_and_hits_it():
    config = registry().weapon("draeger_fgm9")
    sim = ProjectileSim()
    # Launched due north, but the target sits off to the east -- an
    # unguided shot on this heading would never reach it.
    target = Entity(entity_id=2, x=15, y=30, z=0)
    sim.spawn(shooter_at(5, 5, facing=0), config)

    outcomes = []
    for _ in range(200):
        outcomes += sim.step([target], OPEN_MAP, dt=0.05)
        if outcomes:
            break

    assert outcomes, "guided missile never resolved"
    assert outcomes[0].kind == "detonated"
    hit_ids = [e.entity_id for e, _ in outcomes[0].hits]
    assert target.entity_id in hit_ids


def test_guided_projectile_turn_is_limited_by_turn_rate_per_step():
    config = weapon_config_from_dict(
        {
            "bullet": False,
            "fire_interval": 500,
            "auto": False,
            "range": 100,
            "min_damage": 10,
            "max_damage": 20,
            "spread": 90,
            "projectile_speed": 10,
            "guided": True,
            "turn_rate": 30,  # degrees/second -- deliberately slow
        },
        "test_slow_seeker",
    )
    sim = ProjectileSim()
    # Target due east of the launch point -- a 90-degree correction from
    # a north-facing launch, impossible to complete in one 0.1s step at
    # 30 deg/s (3 degrees available).
    target = Entity(entity_id=2, x=50, y=5, z=0)
    projectile = sim.spawn(shooter_at(5, 5, facing=0), config)

    sim.step([target], OPEN_MAP, dt=0.1)
    assert projectile.facing == pytest.approx(3.0, abs=0.01)


def test_guided_projectile_flies_straight_once_it_loses_its_target():
    config = registry().weapon("draeger_fgm9")
    sim = ProjectileSim()
    target = Entity(entity_id=2, x=5, y=25, z=0)
    projectile = sim.spawn(shooter_at(5, 5, facing=0), config)

    sim.step([target], OPEN_MAP, dt=0.05)
    assert projectile.locked_target_id == target.entity_id

    target.state = EntityState.DEAD
    facing_before = projectile.facing
    sim.step([target], OPEN_MAP, dt=0.05)
    assert projectile.locked_target_id is None
    assert projectile.facing == facing_before  # no target left to correct toward


def test_unguided_projectile_never_changes_heading():
    config = registry().weapon("draeger_rpg7")
    assert config.guided is False
    sim = ProjectileSim()
    # Off to the side -- would pull a guided missile's heading if this
    # weapon were guided.
    target = Entity(entity_id=2, x=20, y=15, z=0)
    projectile = sim.spawn(shooter_at(5, 5, facing=0), config)

    for _ in range(10):
        sim.step([target], OPEN_MAP, dt=0.05)
    assert projectile.facing == 0


# --- deployables -----------------------------------------------------------


def test_deployable_does_not_trigger_before_it_arms():
    config = registry().weapon("kovar_claymore")
    sim = DeployableSim()
    owner = shooter_at(5, 5)
    sim.place(owner, config, now=0.0)
    victim = Entity(entity_id=2, x=5, y=6)

    assert sim.step([owner, victim], OPEN_MAP, now=1.0) == []  # arm_time 1500ms


def test_deployable_triggers_on_an_intruder_once_armed():
    config = registry().weapon("kovar_claymore")
    sim = DeployableSim()
    owner = shooter_at(5, 5)
    sim.place(owner, config, now=0.0)
    victim = Entity(entity_id=2, x=5, y=7)

    outcomes = sim.step([owner, victim], OPEN_MAP, now=2.0)
    assert outcomes and outcomes[0].kind == "detonated"
    assert victim.entity_id in [e.entity_id for e, _ in outcomes[0].hits]
    assert sim.deployables == {}, "should be consumed by detonating"


def test_deployable_ignores_its_owner():
    config = registry().weapon("kovar_claymore")
    sim = DeployableSim()
    owner = shooter_at(5, 5)
    sim.place(owner, config, now=0.0)

    assert sim.step([owner], OPEN_MAP, now=2.0) == []


def test_deployable_expires_when_given_a_lifetime():
    config = weapon_config_from_dict(
        {
            "bullet": False,
            "fire_interval": 1000,
            "auto": False,
            "range": 1,
            "min_damage": 10,
            "max_damage": 20,
            "spread": 0,
            "behavior": "deployable",
            "trigger_radius": 3,
            "blast_radius": 5,
            "lifetime": 5000,
        },
        "test_mine",
    )
    sim = DeployableSim()
    sim.place(shooter_at(5, 5), config, now=0.0)

    assert sim.step([], OPEN_MAP, now=6.0) == []
    assert sim.deployables == {}


# --- content validation of the new fields ----------------------------------


def test_shipped_content_still_validates():
    assert registry().errors == []


def test_proving_ground_still_parses():
    assert parse_map_file(str(CONTENT_DIR / "maps" / "proving_ground.map")).name


# --- server wiring ---------------------------------------------------------


def make_server():
    from iron_front.server.main import Server

    return Server()


def test_firing_an_explosive_spawns_a_projectile_not_an_instant_hit():
    server = make_server()
    server.default_weapon = server.content.weapon("draeger_rpg7")
    entity = server.world.spawn()
    server.weapon_states[entity.entity_id] = WeaponState(config=server.default_weapon)

    asyncio.run(server._handle_fire(entity.entity_id))

    assert len(server.projectiles.projectiles) == 1
    kinds = [e["type"] for e in server._pending_events]
    assert "projectile_spawned" in kinds
    assert "damage" not in kinds


def test_guided_flag_spawns_a_projectile_even_for_a_hitscan_weapon():
    # guided isn't its own behavior class -- it's a flag any weapon can
    # carry, and it always wins: a plain hitscan pistol with
    # guided:true fires a homing shot instead of resolving instantly.
    config = weapon_config_from_dict(
        {
            "bullet": True,
            "fire_interval": 300,
            "auto": False,
            "range": 40,
            "min_damage": 15,
            "max_damage": 25,
            "spread": 10,
            "guided": True,
            "turn_rate": 45,
        },
        "test_guided_pistol",
    )
    assert behavior_for(config) is WeaponBehavior.HITSCAN  # unchanged by guided
    server = make_server()
    entity = server.world.spawn()
    server.weapon_states[entity.entity_id] = WeaponState(config=config)

    asyncio.run(server._handle_fire(entity.entity_id))

    assert len(server.projectiles.projectiles) == 1
    kinds = [e["type"] for e in server._pending_events]
    assert "projectile_spawned" in kinds
    assert "damage" not in kinds


def test_placing_a_deployable_leaves_it_in_the_world():
    server = make_server()
    server.default_weapon = server.content.weapon("kovar_claymore")
    entity = server.world.spawn()
    server.weapon_states[entity.entity_id] = WeaponState(config=server.default_weapon)
    # Phase 4.2: deployables are consumables -- placing one spends it.
    server.inventories[entity.entity_id] = Inventory(counts={"kovar_claymore": 1})

    asyncio.run(server._handle_fire(entity.entity_id))

    assert len(server.deployables.deployables) == 1
    assert "deployable_placed" in [e["type"] for e in server._pending_events]


def test_a_blast_damages_through_the_server_tick():
    server = make_server()
    config = server.content.weapon("ostmark_m67_frag")
    thrower = server.world.spawn()
    victim = server.world.spawn()
    victim.x, victim.y, victim.z = thrower.x, thrower.y + 2, thrower.z
    server.projectiles.spawn(thrower, config)

    for _ in range(60):
        server._resolve_explosives(0.1)
        if victim.hp < 100:
            break

    assert victim.hp < 100
    assert "explosion" in [e["type"] for e in server._pending_events]


def test_an_explosion_is_heard_even_when_its_thrower_is_out_of_range():
    """Position-anchored events can't follow entity visibility -- the
    blast that kills you would otherwise arrive silently."""
    server = make_server()
    viewer = server.world.spawn()
    viewer.x, viewer.y = 0.0, 0.0
    explosion = {"type": "explosion", "x": 5.0, "y": 5.0, "z": 0.0, "radius": 8.0}

    assert server._event_visible_to(explosion, viewer, visible_ids=set())

    distant = {**explosion, "x": 500.0, "y": 500.0}
    assert not server._event_visible_to(distant, viewer, visible_ids=set())


def test_exiting_an_airborne_vehicle_leaves_the_pilot_falling():
    # z rides the vehicle's; without the airborne handoff a mid-air exit
    # stranded the player floating at altitude (Phase 2.5 found it).
    server = make_server()
    heli_config = server.content.vehicle("voss_attack_helicopter")
    vehicle = server.vehicles.spawn(heli_config, 35.0, 35.0, 0.0)
    entity = server.world.spawn()
    vehicle.occupants["driver"] = entity.entity_id
    entity.vehicle_id = vehicle.vehicle_id
    entity.seat = "driver"
    entity.x, entity.y, entity.z = vehicle.x, vehicle.y, 30.0

    server._handle_exit_vehicle(entity.entity_id)
    assert entity.vehicle_id is None
    assert entity.airborne  # falling, not frozen at 30 units up
    for _ in range(200):  # ...and actually comes down (~4.5s of ticks)
        server.world.gravity_tick(1 / 20)
        if not entity.airborne:
            break
    assert entity.airborne is False
    assert entity.z == 0.0


def test_a_destroyed_vehicle_ejects_its_crew_into_a_fall():
    server = make_server()
    heli_config = server.content.vehicle("voss_attack_helicopter")
    vehicle = server.vehicles.spawn(heli_config, 35.0, 35.0, 0.0)
    entity = server.world.spawn()
    vehicle.occupants["driver"] = entity.entity_id
    entity.vehicle_id = vehicle.vehicle_id
    entity.seat = "driver"
    entity.x, entity.y, entity.z = vehicle.x, vehicle.y, 30.0

    vehicle.apply_damage(10_000.0)
    assert vehicle.destroyed
    server._vacate_seat(entity)
    assert entity.airborne


def test_destroyed_map_vehicle_respawns_at_its_authored_home():
    from iron_front.server.main import Server

    server = Server(vehicle_respawn_delay=0)
    vehicle = next(iter(server.vehicles.vehicles.values()))
    original_id = vehicle.vehicle_id
    home = server._vehicle_spawn_for[original_id]
    outcome = SimpleNamespace(
        x=vehicle.x,
        y=vehicle.y,
        z=vehicle.z,
        projectile=SimpleNamespace(
            blast_radius=1.0,
            min_damage=vehicle.config.hp * 2,
            max_damage=vehicle.config.hp * 2,
        ),
    )

    server._damage_nearby_vehicles(outcome)
    assert original_id in server._vehicle_respawn_at
    server._process_vehicle_respawns()

    assert original_id not in server.vehicles.vehicles
    replacement = server.vehicles.vehicles[max(server.vehicles.vehicles)]
    assert replacement.config.vehicle_id == home.vehicle_id
    assert (replacement.x, replacement.y, replacement.z) == (home.x, home.y, home.z)
    assert any(event["type"] == "vehicle_respawned" for event in server._pending_events)


# --- progression: XP, ranks, stats (Phase 4.1) -------------------------------


def make_progression_server(monkeypatch):
    """A Server with the DB write path stubbed (no Postgres here) and
    rank-up announces captured instead of sent."""
    server = make_server()
    captured_announces: list[tuple[int, Announce]] = []

    async def fake_record(killer_pid, victim_pid, xp_awarded=0):
        return None

    async def fake_send(entity_id, announce):
        captured_announces.append((entity_id, announce))

    monkeypatch.setattr(server, "_record_kill_stats", fake_record)
    monkeypatch.setattr(server, "_send_announce", fake_send)
    return server, captured_announces


async def test_kill_awards_xp_and_announces_the_rank_crossing(monkeypatch):
    server, announces = make_progression_server(monkeypatch)
    server.kill_xp = 500  # one kill: Recruit (0) -> Private (500)
    attacker = server.world.spawn(player_id="p1")
    victim = server.world.spawn(player_id="p2")

    victim.hp = 1.0
    server._apply_hit(victim, 50.0, attacker_id=attacker.entity_id)
    await asyncio.sleep(0)  # let the announce task run

    assert server.player_xp[attacker.entity_id] == 500
    assert server.player_kills[attacker.entity_id] == 1
    assert server.player_deaths[victim.entity_id] == 1
    rank_ups = [a for _, a in announces if a.kind == "rank_up"]
    assert len(rank_ups) == 1
    assert rank_ups[0].text == "Promoted to Private."
    assert rank_ups[0].data["xp"] == 500


async def test_kill_without_a_rank_crossing_is_silent(monkeypatch):
    server, announces = make_progression_server(monkeypatch)
    server.kill_xp = 100  # 0 -> 100: still Recruit
    attacker = server.world.spawn(player_id="p1")
    victim = server.world.spawn(player_id="p2")

    victim.hp = 1.0
    server._apply_hit(victim, 50.0, attacker_id=attacker.entity_id)
    await asyncio.sleep(0)

    assert server.player_xp[attacker.entity_id] == 100
    assert not [a for _, a in announces if a.kind == "rank_up"]


async def test_multi_threshold_crossing_announces_once(monkeypatch):
    server, announces = make_progression_server(monkeypatch)
    server.kill_xp = 20000  # 0 -> 20000: past General's 27500? no: Major (18000)
    attacker = server.world.spawn(player_id="p1")
    victim = server.world.spawn(player_id="p2")

    victim.hp = 1.0
    server._apply_hit(victim, 50.0, attacker_id=attacker.entity_id)
    await asyncio.sleep(0)

    rank_ups = [a for _, a in announces if a.kind == "rank_up"]
    assert len(rank_ups) == 1
    assert rank_ups[0].data["rank"] == "Major"


async def test_progression_off_means_no_xp_and_no_announce(monkeypatch):
    server, announces = make_progression_server(monkeypatch)
    server.rank_ladder = None
    attacker = server.world.spawn(player_id="p1")
    victim = server.world.spawn(player_id="p2")

    victim.hp = 1.0
    server._apply_hit(victim, 50.0, attacker_id=attacker.entity_id)

    assert server.player_xp.get(attacker.entity_id, 0) == 0  # no xp key written
    assert server.player_kills[attacker.entity_id] == 1  # tallies still move
    assert announces == []


def test_stats_text_covers_the_ladder_edges(monkeypatch):
    server, _ = make_progression_server(monkeypatch)
    entity = server.world.spawn(player_id="p1")

    server.player_kills[entity.entity_id] = 7
    server.player_deaths[entity.entity_id] = 2
    server.player_xp[entity.entity_id] = 1400
    text, data = server._stats_text(entity.entity_id)
    assert text == "7 kills, 2 deaths. 1,400 XP. Rank: Private. 100 XP to Corporal."
    assert data == {
        "kills": 7,
        "deaths": 2,
        "xp": 1400,
        "rank": "Private",
        "xp_to_next": 100,
    }

    server.player_xp[entity.entity_id] = 10**9  # topped out
    text, data = server._stats_text(entity.entity_id)
    assert text == "7 kills, 2 deaths. 1,000,000,000 XP. Rank: General."
    assert "xp_to_next" not in data


def test_stats_text_without_a_ladder_still_speaks_kills(monkeypatch):
    server, _ = make_progression_server(monkeypatch)
    server.rank_ladder = None
    entity = server.world.spawn(player_id="p1")
    server.player_kills[entity.entity_id] = 3
    server.player_deaths[entity.entity_id] = 1
    text, data = server._stats_text(entity.entity_id)
    assert text == "3 kills, 1 deaths."
    assert data == {"kills": 3, "deaths": 1, "xp": 0}


async def test_stats_intent_announces_to_the_asker(monkeypatch):
    server, announces = make_progression_server(monkeypatch)
    entity = server.world.spawn(player_id="p1")
    server.player_xp[entity.entity_id] = 600

    await server._handle_stats(entity.entity_id)
    assert len(announces) == 1
    target_id, announce = announces[0]
    assert target_id == entity.entity_id
    assert announce.kind == "stats"
    assert "Private" in announce.text


async def test_leaderboard_announces_rows(monkeypatch):
    server, announces = make_progression_server(monkeypatch)

    class FakeStatsRepo:
        def __init__(self, session):
            pass

        async def top_by_kills(self, limit=5):
            return [("alice", 12), ("bob", 3)]

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("iron_front.server.main.StatsRepo", FakeStatsRepo)
    monkeypatch.setattr("iron_front.server.main.async_session", FakeSession)

    entity = server.world.spawn(player_id="p1")
    await server._handle_leaderboard(entity.entity_id)
    _, announce = announces[0]
    assert announce.text == "Top players by kills: alice 12, bob 3."
    assert announce.data["rows"][0] == {"username": "alice", "kills": 12}


async def test_leaderboard_speaks_when_the_db_is_down(monkeypatch):
    server, announces = make_progression_server(monkeypatch)

    class BrokenSession:
        async def __aenter__(self):
            raise OSError("no database")

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("iron_front.server.main.async_session", BrokenSession)

    entity = server.world.spawn(player_id="p1")
    await server._handle_leaderboard(entity.entity_id)
    _, announce = announces[0]
    assert announce.kind == "leaderboard"
    assert "unavailable" in announce.text


async def test_leaderboard_with_no_kills_yet(monkeypatch):
    server, announces = make_progression_server(monkeypatch)

    class FakeStatsRepo:
        def __init__(self, session):
            pass

        async def top_by_kills(self, limit=5):
            return []

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("iron_front.server.main.StatsRepo", FakeStatsRepo)
    monkeypatch.setattr("iron_front.server.main.async_session", FakeSession)

    entity = server.world.spawn(player_id="p1")
    await server._handle_leaderboard(entity.entity_id)
    _, announce = announces[0]
    assert announce.text == "No kills recorded yet."
