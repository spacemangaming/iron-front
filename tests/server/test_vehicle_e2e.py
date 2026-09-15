"""Phase 2.4 exit test: entering, driving, and exiting a real spawned
vehicle over the network, plus a mounted weapon firing from a gunner
seat -- checked against the real content/maps/proving_ground.map roster
(server_obj.vehicles is populated from its `vehicle:` directives at
Server construction, same as any other running_server fixture use).
"""
from __future__ import annotations

import uuid

from iron_front.common.crypto import send_secure_message
from iron_front.common.protocol import Intent
from iron_front.server.db.repo.players import PlayerRepo
from tests.server.test_combat_e2e import _drain_events
from tests.server.test_end_to_end import _register


def _first_vehicle_of_type(server_obj, vehicle_type: str):
    return next(
        v for v in server_obj.vehicles.vehicles.values() if v.config.vehicle_id == vehicle_type
    )


async def test_enter_drive_and_exit_a_vehicle(running_server, db_session):
    server_obj, port = running_server
    name = f"e2e_{uuid.uuid4().hex[:12]}"
    reader, writer, channel, welcome = await _register(port, name)
    entity_id = welcome.data["entity_id"]

    try:
        buggy = _first_vehicle_of_type(server_obj, "voss_scout_buggy")
        entity = server_obj.world.entities[entity_id]
        entity.x, entity.y = buggy.x, buggy.y  # walk up to it, via reach-in

        await send_secure_message(
            writer, Intent(kind="enter_vehicle", data={"vehicle_id": buggy.vehicle_id}), channel
        )
        events = await _drain_events(reader, channel, duration=0.4)
        entered = next(ev for ev in events if ev["type"] == "entered_vehicle")
        assert entered["vehicle_id"] == buggy.vehicle_id
        assert entered["seat"] == "driver"
        assert entity.vehicle_id == buggy.vehicle_id
        assert entity.seat == "driver"
        assert buggy.occupants["driver"] == entity_id

        start_y = buggy.y
        await send_secure_message(
            writer, Intent(kind="move", data={"dx": 0.0, "dy": 1.0}), channel
        )
        await _drain_events(reader, channel, duration=0.3)
        assert buggy.y != start_y, "driver's move intent should have driven the vehicle"
        # The rider's own entity tracks the vehicle, not an independent walk.
        assert (entity.x, entity.y, entity.z) == (buggy.x, buggy.y, buggy.z)

        await send_secure_message(writer, Intent(kind="exit_vehicle"), channel)
        events = await _drain_events(reader, channel, duration=0.4)
        exited = next(ev for ev in events if ev["type"] == "exited_vehicle")
        assert exited["vehicle_id"] == buggy.vehicle_id
        assert entity.vehicle_id is None
        assert entity.seat is None
        assert "driver" not in buggy.occupants
    finally:
        writer.close()
        player = await PlayerRepo(db_session).get_by_username(name)
        if player is not None:
            await db_session.delete(player)
            await db_session.commit()


async def test_switch_seat_cycles_to_the_next_empty_seat(running_server, db_session):
    server_obj, port = running_server
    name = f"e2e_{uuid.uuid4().hex[:12]}"
    reader, writer, channel, welcome = await _register(port, name)
    entity_id = welcome.data["entity_id"]

    try:
        apc = _first_vehicle_of_type(server_obj, "roskam_apc")  # seats: driver, gunner, passenger x2
        entity = server_obj.world.entities[entity_id]
        entity.x, entity.y = apc.x, apc.y

        await send_secure_message(
            writer, Intent(kind="enter_vehicle", data={"vehicle_id": apc.vehicle_id}), channel
        )
        events = await _drain_events(reader, channel, duration=0.4)
        assert next(ev for ev in events if ev["type"] == "entered_vehicle")["seat"] == "driver"

        await send_secure_message(writer, Intent(kind="switch_seat"), channel)
        events = await _drain_events(reader, channel, duration=0.4)
        switched = next(ev for ev in events if ev["type"] == "switched_seat")
        assert switched["seat"] == "gunner"
        assert entity.seat == "gunner"
        assert apc.occupants["gunner"] == entity_id
        assert "driver" not in apc.occupants
    finally:
        writer.close()
        player = await PlayerRepo(db_session).get_by_username(name)
        if player is not None:
            await db_session.delete(player)
            await db_session.commit()


async def test_switch_seat_when_not_in_a_vehicle_is_ignored(running_server, db_session):
    _server_obj, port = running_server
    name = f"e2e_{uuid.uuid4().hex[:12]}"
    reader, writer, channel, _welcome = await _register(port, name)

    try:
        await send_secure_message(writer, Intent(kind="switch_seat"), channel)
        events = await _drain_events(reader, channel, duration=0.3)
        assert not any(ev["type"] == "switched_seat" for ev in events)
    finally:
        writer.close()
        player = await PlayerRepo(db_session).get_by_username(name)
        if player is not None:
            await db_session.delete(player)
            await db_session.commit()


async def test_entering_too_far_from_a_vehicle_is_ignored(running_server, db_session):
    server_obj, port = running_server
    name = f"e2e_{uuid.uuid4().hex[:12]}"
    reader, writer, channel, welcome = await _register(port, name)
    entity_id = welcome.data["entity_id"]

    try:
        buggy = _first_vehicle_of_type(server_obj, "voss_scout_buggy")
        entity = server_obj.world.entities[entity_id]
        entity.x, entity.y = buggy.x + 500.0, buggy.y  # far away

        await send_secure_message(
            writer, Intent(kind="enter_vehicle", data={"vehicle_id": buggy.vehicle_id}), channel
        )
        events = await _drain_events(reader, channel, duration=0.4)
        assert not any(ev["type"] == "entered_vehicle" for ev in events)
        assert entity.vehicle_id is None
    finally:
        writer.close()
        player = await PlayerRepo(db_session).get_by_username(name)
        if player is not None:
            await db_session.delete(player)
            await db_session.commit()


async def test_mounted_weapon_fires_from_the_gunner_seat(running_server, db_session):
    server_obj, port = running_server
    name_gunner = f"e2e_{uuid.uuid4().hex[:12]}"
    name_target = f"e2e_{uuid.uuid4().hex[:12]}"
    reader_g, writer_g, channel_g, welcome_g = await _register(port, name_gunner)
    _reader_t, writer_t, _channel_t, welcome_t = await _register(port, name_target)
    gunner_id = welcome_g.data["entity_id"]
    target_id = welcome_t.data["entity_id"]

    try:
        apc = _first_vehicle_of_type(server_obj, "roskam_apc")
        gunner = server_obj.world.entities[gunner_id]
        target = server_obj.world.entities[target_id]

        # Reach-in seat assignment (seat-order assignment via a real
        # enter_vehicle intent is covered by test_vehicle.py's unit
        # tests) -- this test is specifically about the fire redirect.
        gunner.vehicle_id, gunner.seat = apc.vehicle_id, "gunner"
        apc.occupants["gunner"] = gunner_id
        gunner.x, gunner.y, gunner.z, gunner.facing = apc.x, apc.y, apc.z, 0.0
        target.x, target.y = apc.x, apc.y + 5.0  # dead ahead

        await send_secure_message(writer_g, Intent(kind="fire"), channel_g)
        events = await _drain_events(reader_g, channel_g, duration=0.4)

        shot = next(ev for ev in events if ev["type"] == "shot_fired")
        assert shot["entity_id"] == gunner_id  # attributed to the player, not the vehicle
        assert shot["weapon_id"] == "roskam_m240"
        damage = next(ev for ev in events if ev["type"] == "damage")
        assert damage["entity_id"] == target_id
        assert damage["shooter_id"] == gunner_id
    finally:
        writer_g.close()
        writer_t.close()
        for name in (name_gunner, name_target):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()


async def test_turreted_gunner_can_hit_a_target_off_the_hulls_facing(running_server, db_session):
    """The Roskam APC is turreted -- a target the hull isn't even facing
    should still be hittable once the gunner's own turn intent swings the
    turret onto it, proving the fire redirect really aims from
    Vehicle.aim_point (the turret) and not the hull."""
    server_obj, port = running_server
    name_gunner = f"e2e_{uuid.uuid4().hex[:12]}"
    name_target = f"e2e_{uuid.uuid4().hex[:12]}"
    reader_g, writer_g, channel_g, welcome_g = await _register(port, name_gunner)
    _reader_t, writer_t, _channel_t, welcome_t = await _register(port, name_target)
    gunner_id = welcome_g.data["entity_id"]
    target_id = welcome_t.data["entity_id"]

    try:
        apc = _first_vehicle_of_type(server_obj, "roskam_apc")
        assert apc.config.turreted is True
        gunner = server_obj.world.entities[gunner_id]
        target = server_obj.world.entities[target_id]

        gunner.vehicle_id, gunner.seat = apc.vehicle_id, "gunner"
        apc.occupants["gunner"] = gunner_id
        apc.facing = 0.0  # hull facing north
        gunner.x, gunner.y, gunner.z, gunner.facing = apc.x, apc.y, apc.z, 0.0
        target.x, target.y = apc.x + 5.0, apc.y  # due east -- not where the hull points

        # Firing before the turret turns onto the target should miss.
        await send_secure_message(writer_g, Intent(kind="fire"), channel_g)
        events = await _drain_events(reader_g, channel_g, duration=0.4)
        assert not any(
            ev["type"] == "damage" and ev["entity_id"] == target_id for ev in events
        )

        # Swing the turret east (90 degrees), independent of the hull.
        for _ in range(5):  # turn_rate=20 -> needs several presses to reach 90
            await send_secure_message(
                writer_g, Intent(kind="turn", data={"facing": 90.0}), channel_g
            )
            await _drain_events(reader_g, channel_g, duration=0.1)
        assert apc.turret_facing == 90.0
        assert apc.facing == 0.0  # hull untouched by the gunner's turret turn

        await send_secure_message(writer_g, Intent(kind="fire"), channel_g)
        events = await _drain_events(reader_g, channel_g, duration=0.4)
        damage = next(ev for ev in events if ev["type"] == "damage")
        assert damage["entity_id"] == target_id
        assert damage["shooter_id"] == gunner_id
    finally:
        writer_g.close()
        writer_t.close()
        for name in (name_gunner, name_target):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()


async def test_tank_turret_hits_a_target_off_the_hulls_facing(running_server, db_session):
    """Phase 2.4 Tier 2: the new stahl_mbt reuses the exact same turreted
    fire redirect the roskam_apc proved above -- this confirms it carries
    over to new content, not just the one vehicle it was built against."""
    server_obj, port = running_server
    name_gunner = f"e2e_{uuid.uuid4().hex[:12]}"
    name_target = f"e2e_{uuid.uuid4().hex[:12]}"
    reader_g, writer_g, channel_g, welcome_g = await _register(port, name_gunner)
    _reader_t, writer_t, _channel_t, welcome_t = await _register(port, name_target)
    gunner_id = welcome_g.data["entity_id"]
    target_id = welcome_t.data["entity_id"]

    try:
        tank = _first_vehicle_of_type(server_obj, "stahl_mbt")
        assert tank.config.turreted is True
        gunner = server_obj.world.entities[gunner_id]
        target = server_obj.world.entities[target_id]

        gunner.vehicle_id, gunner.seat = tank.vehicle_id, "gunner"
        tank.occupants["gunner"] = gunner_id
        tank.facing = 0.0
        gunner.x, gunner.y, gunner.z, gunner.facing = tank.x, tank.y, tank.z, 0.0
        target.x, target.y = tank.x + 5.0, tank.y  # due east, off the hull's facing

        for _ in range(8):  # turn_rate=12 -> several presses to reach 90
            await send_secure_message(
                writer_g, Intent(kind="turn", data={"facing": 90.0}), channel_g
            )
            await _drain_events(reader_g, channel_g, duration=0.1)
        assert tank.turret_facing == 90.0
        assert tank.facing == 0.0

        await send_secure_message(writer_g, Intent(kind="fire"), channel_g)
        events = await _drain_events(reader_g, channel_g, duration=0.4)
        shot = next(ev for ev in events if ev["type"] == "shot_fired")
        assert shot["weapon_id"] == "roskam_m2hb"
        damage = next(ev for ev in events if ev["type"] == "damage")
        assert damage["entity_id"] == target_id
    finally:
        writer_g.close()
        writer_t.close()
        for name in (name_gunner, name_target):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()


async def test_patrol_boat_drives_across_water_a_ground_vehicle_cannot_enter(
    running_server, db_session
):
    """Phase 2.4 Tier 2: proves the terrain gate both ways at once -- the
    boat can cross its own water, and a ground vehicle placed at the same
    spot can't follow it in."""
    server_obj, port = running_server
    name = f"e2e_{uuid.uuid4().hex[:12]}"
    reader, writer, channel, welcome = await _register(port, name)
    entity_id = welcome.data["entity_id"]

    try:
        boat = _first_vehicle_of_type(server_obj, "roskam_patrol_boat")
        assert boat.config.terrain == "water"
        entity = server_obj.world.entities[entity_id]
        entity.x, entity.y = boat.x, boat.y

        await send_secure_message(
            writer, Intent(kind="enter_vehicle", data={"vehicle_id": boat.vehicle_id}), channel
        )
        await _drain_events(reader, channel, duration=0.4)
        assert entity.vehicle_id == boat.vehicle_id

        start_y = boat.y
        await send_secure_message(writer, Intent(kind="move", data={"dx": 0.0, "dy": 1.0}), channel)
        await _drain_events(reader, channel, duration=0.3)
        assert boat.y != start_y, "the boat should drive freely within its own water"

        # A ground vehicle (reach-in, not a real enter_vehicle -- this is
        # about VehicleSim.drive()'s terrain gate, not seat assignment)
        # dropped at the boat's own position can't move it onto water.
        buggy = _first_vehicle_of_type(server_obj, "voss_scout_buggy")
        buggy.x, buggy.y, buggy.z, buggy.facing = boat.x, boat.y, boat.z, 0.0
        assert (
            server_obj.vehicles.drive(buggy.vehicle_id, dx=0.0, dy=1.0, world=server_obj.world)
            is False
        )
    finally:
        writer.close()
        player = await PlayerRepo(db_session).get_by_username(name)
        if player is not None:
            await db_session.delete(player)
            await db_session.commit()


async def test_pilot_flies_the_helicopter_end_to_end(running_server, db_session):
    """Phase 2.5 exit path: board the helicopter, climb until airborne
    (took_off event), then descend through the wheels-off line and touch
    down (landed event) -- over the real content roster and the real
    intent wire, exactly the loop a blind pilot runs."""
    server_obj, port = running_server
    name = f"heli_{uuid.uuid4().hex[:12]}"
    reader, writer, channel, welcome = await _register(port, name)
    entity_id = welcome.data["entity_id"]

    try:
        heli = _first_vehicle_of_type(server_obj, "voss_attack_helicopter")
        entity = server_obj.world.entities[entity_id]
        entity.x, entity.y = heli.x, heli.y

        await send_secure_message(
            writer, Intent(kind="enter_vehicle", data={"vehicle_id": heli.vehicle_id}), channel
        )
        events = await _drain_events(reader, channel, duration=0.4)
        assert next(ev for ev in events if ev["type"] == "entered_vehicle")

        # Hold climb: move intents carry dz now, one per poll tick.
        for _ in range(30):
            await send_secure_message(
                writer, Intent(kind="move", data={"dx": 0.0, "dy": 0.0, "dz": 1.0}), channel
            )
        events = await _drain_events(reader, channel, duration=0.5)
        took_off = next(ev for ev in events if ev["type"] == "took_off")
        assert took_off["vehicle_id"] == heli.vehicle_id
        assert heli.airborne
        assert entity.z == heli.z  # the pilot rides the vehicle's altitude

        # Hold descend all the way back down and onto the pad.
        for _ in range(80):
            await send_secure_message(
                writer, Intent(kind="move", data={"dx": 0.0, "dy": 0.0, "dz": -1.0}), channel
            )
        events = await _drain_events(reader, channel, duration=0.8)
        landed = next(ev for ev in events if ev["type"] == "landed")
        assert landed["vehicle_id"] == heli.vehicle_id
        assert not heli.airborne
    finally:
        await send_secure_message(writer, Intent(kind="exit_vehicle"), channel)
