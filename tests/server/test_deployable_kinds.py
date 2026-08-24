"""Plan 2.3b: the §7b entries that needed mechanics, not just data --
cover that blocks shots, resupply crates, and stun.
"""
from __future__ import annotations

import time

import pytest

from iron_front.common.mapformat import parse_map
from iron_front.server.combat.damage import entities_in_blast
from iron_front.server.combat.projectile import DeployableSim, ProjectileSim
from iron_front.server.combat.weapon import WeaponState, resolve_hitscan
from iron_front.server.content.loader import ContentRegistry
from iron_front.server.entity import Entity, EntityState

OPEN_MAP = parse_map(
    "mapname:open\nmaxx:200\nmaxy:200\nmaxz:50\n"
    "platform:0:200:0:200:0:0:concrete\nspawn:5:5:0\n"
)

registry = ContentRegistry.load()


def entity_at(entity_id: int, x: float, y: float, facing: float = 0.0) -> Entity:
    return Entity(entity_id=entity_id, x=x, y=y, z=0.0, facing=facing)


# --- ballistic shield (cover) ----------------------------------------------


def test_a_deployed_shield_blocks_a_shot():
    """The whole point of the thing: cover you place yourself has to work
    like cover the map gave you."""
    config = registry.weapon("roskam_ballistic_shield")
    sim = DeployableSim()
    shooter = entity_at(1, 5, 5, facing=0)
    target = entity_at(2, 5, 15)
    blocker = entity_at(3, 5, 10)
    sim.place(blocker, config, now=0.0)

    gun = registry.weapon("berkel_ar15")
    hit, _ = resolve_hitscan(shooter, [target], gun, OPEN_MAP, cover=sim.cover())
    assert hit is None

    without_cover, _ = resolve_hitscan(shooter, [target], gun, OPEN_MAP)
    assert without_cover is target, "sanity: the shot connects with no shield"


def test_a_shield_does_not_detonate_or_trigger():
    """Inert geometry. A shield that went off when someone walked past
    would be a mine with extra steps."""
    config = registry.weapon("roskam_ballistic_shield")
    sim = DeployableSim()
    owner = entity_at(1, 5, 5)
    sim.place(owner, config, now=0.0)
    intruder = entity_at(2, 5, 6)

    assert sim.step([owner, intruder], OPEN_MAP, now=60.0) == []
    assert len(sim.deployables) == 1


def test_a_shield_blocks_a_blast_too():
    """A shield that stopped bullets but not shrapnel would be a
    confusing half-measure for a player who only hears the outcome."""
    config = registry.weapon("roskam_ballistic_shield")
    sim = DeployableSim()
    sheltered = entity_at(2, 5, 15)
    sim.place(entity_at(1, 5, 10), config, now=0.0)

    hits = entities_in_blast(
        [sheltered], 5, 5, 0, radius=30, min_damage=10, max_damage=100,
        map_data=OPEN_MAP, cover=sim.cover(),
    )
    assert hits == []


def test_a_mine_is_not_treated_as_cover():
    config = registry.weapon("kovar_claymore")
    sim = DeployableSim()
    sim.place(entity_at(1, 5, 10), config, now=0.0)
    assert sim.cover() == []


# --- resupply crate ---------------------------------------------------------


def test_a_crate_refills_a_spent_magazine():
    config = registry.weapon("falken_resupply_crate")
    sim = DeployableSim()
    user = entity_at(1, 5, 5)
    sim.place(user, config, now=0.0)

    state = WeaponState(config=registry.weapon("berkel_ar15"))
    state.ammo = 0
    assert sim.resupply_near(user) is not None
    state.refill()
    assert state.ammo == registry.weapon("berkel_ar15").mag_size


def test_refilling_cancels_a_reload_in_flight():
    """A crate hands you a full magazine; waiting out a reload you no
    longer need would be strictly worse than not using it."""
    state = WeaponState(config=registry.weapon("berkel_ar15"))
    state.ammo = 0
    state.start_reload()
    assert state.reloading

    state.refill()
    assert not state.reloading
    assert state.ammo == registry.weapon("berkel_ar15").mag_size


def test_a_crate_is_out_of_reach_when_you_walk_away():
    config = registry.weapon("falken_resupply_crate")
    sim = DeployableSim()
    sim.place(entity_at(1, 5, 5), config, now=0.0)
    assert sim.resupply_near(entity_at(2, 50, 50)) is None


def test_the_nearest_crate_wins():
    config = registry.weapon("falken_resupply_crate")
    sim = DeployableSim()
    far = sim.place(entity_at(1, 5, 7.5), config, now=0.0)
    near = sim.place(entity_at(2, 5, 5.5), config, now=0.0)
    found = sim.resupply_near(entity_at(3, 5, 5))
    assert found is near and found is not far


def test_refill_is_a_no_op_for_an_infinite_ammo_weapon():
    state = WeaponState(config=registry.weapon("falken_combat_knife"))
    state.refill()
    assert state.infinite_ammo


# --- flash-stun -------------------------------------------------------------


def test_a_flash_stuns_everyone_in_range_including_through_zero_damage():
    """It does no damage at all, so `hits` stays empty -- the effect
    lives entirely in `stunned`."""
    config = registry.weapon("stahl_flash_stun")
    assert config.max_damage == 0

    sim = ProjectileSim()
    thrower = entity_at(1, 5, 5, facing=0)
    victim = entity_at(2, 5, 12)
    sim.spawn(thrower, config)

    outcomes = []
    for _ in range(60):
        outcomes += sim.step([thrower, victim], OPEN_MAP, dt=0.1)
        if outcomes:
            break

    assert outcomes and outcomes[0].kind == "detonated"
    assert outcomes[0].hits == []
    assert victim.entity_id in [e.entity_id for e in outcomes[0].stunned]


def test_the_dead_are_not_stunned():
    config = registry.weapon("stahl_flash_stun")
    sim = ProjectileSim()
    thrower = entity_at(1, 5, 5, facing=0)
    corpse = entity_at(2, 5, 12)
    corpse.state = EntityState.DEAD
    sim.spawn(thrower, config)

    outcomes = []
    for _ in range(60):
        outcomes += sim.step([thrower, corpse], OPEN_MAP, dt=0.1)
        if outcomes:
            break
    assert outcomes and outcomes[0].stunned == []


def test_an_ordinary_grenade_stuns_nobody():
    config = registry.weapon("ostmark_m67_frag")
    assert not config.stun_time


def test_is_stunned_expires_on_its_own():
    entity = entity_at(1, 5, 5)
    now = time.monotonic()
    entity.stunned_until = now + 1.0
    assert entity.is_stunned(now)
    assert not entity.is_stunned(now + 1.5)


def test_an_unstunned_entity_is_never_stunned():
    assert not entity_at(1, 5, 5).is_stunned(time.monotonic())


# --- server wiring ----------------------------------------------------------


@pytest.fixture
def server():
    from iron_front.server.main import Server

    return Server()


def test_a_stunned_player_cannot_shoot(server):
    import asyncio

    from iron_front.common.protocol import Intent

    entity = server.world.spawn()
    server.weapon_states[entity.entity_id] = WeaponState(config=server.default_weapon)
    server._apply_stun(entity, 3000)
    server._pending_events.clear()

    asyncio.run(server.handle_intent(entity.entity_id, Intent(kind="fire")))
    assert [e for e in server._pending_events if e["type"] == "shot_fired"] == []


def test_a_stunned_player_can_still_move(server):
    """A stun that also froze you would be indistinguishable from a
    disconnect, and stumbling clear is the counterplay."""
    import asyncio

    from iron_front.common.protocol import Intent

    entity = server.world.spawn()
    server._apply_stun(entity, 3000)
    before = (entity.x, entity.y)

    asyncio.run(
        server.handle_intent(entity.entity_id, Intent(kind="move", data={"dx": 1.0, "dy": 0.0}))
    )
    assert (entity.x, entity.y) != before


def test_a_second_flash_never_shortens_the_first(server):
    entity = server.world.spawn()
    server._apply_stun(entity, 5000)
    long_stun = entity.stunned_until
    server._apply_stun(entity, 500)
    assert entity.stunned_until == long_stun


def test_stunning_emits_a_positioned_event(server):
    entity = server.world.spawn()
    server._apply_stun(entity, 4000)
    events = [e for e in server._pending_events if e["type"] == "stunned"]
    assert events and events[0]["duration_ms"] == 4000
    assert "x" in events[0] and "y" in events[0]


def test_a_crate_resupplies_through_the_interact_intent(server):
    import asyncio

    from iron_front.common.protocol import Intent

    entity = server.world.spawn()
    state = WeaponState(config=server.content.weapon("berkel_ar15"))
    state.ammo = 0
    server.weapon_states[entity.entity_id] = state
    server.deployables.place(entity, server.content.weapon("falken_resupply_crate"))

    asyncio.run(server.handle_intent(entity.entity_id, Intent(kind="interact")))
    assert state.ammo == server.content.weapon("berkel_ar15").mag_size


def test_a_spent_crate_disappears(server):
    import asyncio

    from iron_front.common.protocol import Intent

    entity = server.world.spawn()
    config = server.content.weapon("falken_resupply_crate")
    server.weapon_states[entity.entity_id] = WeaponState(
        config=server.content.weapon("berkel_ar15")
    )
    crate = server.deployables.place(entity, config)
    crate.uses_remaining = 1

    asyncio.run(server.handle_intent(entity.entity_id, Intent(kind="interact")))
    assert crate.deployable_id not in server.deployables.deployables


# --- smoke (server side) ----------------------------------------------------


def test_a_smoke_grenade_leaves_a_cloud_behind(server):
    config = server.content.weapon("voss_m18_smoke")
    thrower = server.world.spawn()
    server.projectiles.spawn(thrower, config)

    for _ in range(80):
        server._resolve_explosives(0.1)
        if server.smoke:
            break

    assert server.smoke, "detonation left no cloud"
    assert server.smoke[0].radius == config.smoke_radius
    assert "smoke_spawned" in [e["type"] for e in server._pending_events]


def test_a_frag_grenade_leaves_no_cloud(server):
    config = server.content.weapon("ostmark_m67_frag")
    thrower = server.world.spawn()
    server.projectiles.spawn(thrower, config)
    for _ in range(80):
        server._resolve_explosives(0.1)
    assert server.smoke == []


def test_a_cloud_clears_when_it_expires(server):
    from iron_front.common.smoke import SmokeCloud

    server.smoke.append(
        SmokeCloud(cloud_id=1, x=0, y=0, z=0, radius=10, expires_at=time.monotonic() - 1)
    )
    server._expire_smoke()
    assert server.smoke == []
    assert "smoke_cleared" in [e["type"] for e in server._pending_events]


def test_a_live_cloud_is_not_cleared_early(server):
    from iron_front.common.smoke import SmokeCloud

    server.smoke.append(
        SmokeCloud(cloud_id=1, x=0, y=0, z=0, radius=10, expires_at=time.monotonic() + 60)
    )
    server._expire_smoke()
    assert len(server.smoke) == 1


def test_smoke_does_no_damage(server):
    """It's a concealment tool, not a weapon -- damage would make it a
    worse frag rather than a different thing."""
    config = server.content.weapon("voss_m18_smoke")
    assert config.max_damage == 0
    assert not config.stun_time
