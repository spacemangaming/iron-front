"""Delta batching (Phase 3.5): per-viewer change tracking, idle
suppression, the nearest-first budget with deferral, out-of-range
`removed` ids, and the heartbeat. These run against the tick's
`_build_delta` directly -- no socket, no tick loop."""
from __future__ import annotations

import time

import pytest

from iron_front.server.main import Server


@pytest.fixture
def server() -> Server:
    return Server()


def entity_ids(delta) -> set[int]:
    return {state["id"] for state in delta.entities}


def park(entity, x: float, y: float = 10.0) -> None:
    entity.x, entity.y = x, y


def settle(server: Server) -> None:
    """The tick loop rebuilds interest once per tick; these tests drive
    _build_delta directly, so they rebuild before asking for a delta."""
    server.interest.rebuild(server.world.entities.values())


def test_first_delta_sends_everything_visible(server: Server):
    a = server.world.spawn(username="a")
    b = server.world.spawn(username="b")
    park(a, 10.0)
    park(b, 14.0)
    settle(server)
    first = server._build_delta(a.entity_id, events=[])
    assert entity_ids(first) == {a.entity_id, b.entity_id}


def test_quiet_viewer_gets_no_delta_at_all(server: Server):
    a = server.world.spawn(username="a")
    b = server.world.spawn(username="b")
    park(a, 10.0)
    park(b, 14.0)
    settle(server)
    server._build_delta(a.entity_id, events=[])
    assert server._build_delta(a.entity_id, events=[]) is None


def test_only_the_mover_is_resent(server: Server):
    a = server.world.spawn(username="a")
    b = server.world.spawn(username="b")
    park(a, 10.0)
    park(b, 14.0)
    settle(server)
    server._build_delta(a.entity_id, events=[])
    b.x += 5.0
    settle(server)
    delta = server._build_delta(a.entity_id, events=[])
    assert entity_ids(delta) == {b.entity_id}


def test_leaving_interest_range_is_named_in_removed(server: Server):
    a = server.world.spawn(username="a")
    b = server.world.spawn(username="b")
    park(a, 10.0)
    park(b, 14.0)
    settle(server)
    server._build_delta(a.entity_id, events=[])
    b.x += 500.0  # far outside the interest radius
    settle(server)
    delta = server._build_delta(a.entity_id, events=[])
    assert b.entity_id in delta.removed
    assert b.entity_id not in entity_ids(delta)


def test_overflow_is_deferred_not_starved(server: Server):
    a = server.world.spawn(username="a")
    crowd = [server.world.spawn(username=f"crowd{i}") for i in range(60)]
    park(a, 5.0)
    for i, entity in enumerate(crowd):
        entity.x = 5.0 + float(i % 10)
        entity.y = 5.0 + float(i // 10)
    settle(server)
    first = server._build_delta(a.entity_id, events=[])
    # the very first delta is the heartbeat: everything, uncapped
    assert entity_ids(first) == {a.entity_id, *(e.entity_id for e in crowd)}

    # now everyone moves at once: the budget caps the send...
    for entity in crowd:
        entity.x += 0.5
    settle(server)
    second = server._build_delta(a.entity_id, events=[])
    assert len(second.entities) <= 48
    sent_second = entity_ids(second)

    # ...and the deferred remainder arrives over the next ticks without
    # anything moving again (the poisoned slots force them out)
    gathered = set(sent_second)
    for _ in range(5):
        settle(server)
        delta = server._build_delta(a.entity_id, events=[])
        if delta is not None:
            gathered |= entity_ids(delta)
        if gathered >= {e.entity_id for e in crowd}:
            break
    expected = {entity.entity_id for entity in crowd}
    assert gathered == expected


def test_heartbeat_resends_everything_after_a_second(server: Server):
    a = server.world.spawn(username="a")
    b = server.world.spawn(username="b")
    park(a, 10.0)
    park(b, 14.0)
    settle(server)
    settle(server)
    server._build_delta(a.entity_id, events=[])
    assert server._build_delta(a.entity_id, events=[]) is None  # quiet
    server._delta_heartbeat[a.entity_id] = time.monotonic() - 2.0
    delta = server._build_delta(a.entity_id, events=[])
    assert entity_ids(delta) == {a.entity_id, b.entity_id}  # full refresh


def test_events_flow_even_when_no_entity_changed(server: Server):
    a = server.world.spawn(username="a")
    b = server.world.spawn(username="b")
    park(a, 10.0)
    park(b, 14.0)
    settle(server)
    server._build_delta(a.entity_id, events=[])
    delta = server._build_delta(
        a.entity_id,
        events=[{"type": "shot_fired", "entity_id": b.entity_id, "weapon_id": "grenner_p9"}],
    )
    assert delta is not None
    assert delta.events and delta.events[0]["type"] == "shot_fired"


def test_squad_mate_is_tracked_through_the_budget(server: Server):
    a = server.world.spawn(username="a")
    b = server.world.spawn(username="b")
    park(a, 10.0)
    park(b, 14.0)
    squad = server.squads.create(a.entity_id, "testers")
    server.squads.invite(squad.squad_id, a.entity_id, b.entity_id)
    server.squads.accept(b.entity_id)
    assert b.entity_id in server._tracked_entity_ids(a.entity_id)
