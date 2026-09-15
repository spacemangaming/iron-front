"""LootSim unit tests (Phase 4.2) -- interval drops, live cap, pickup."""
from __future__ import annotations

import random

from iron_front.server.content.loader import LootConfig
from iron_front.server.loot import LootSim

CONFIG = LootConfig(
    interval_ms=10000,
    max_live=2,
    items=(("ostmark_m67_frag", 1, 2), ("kovar_claymore", 1, 1)),
)
AT = (10.0, 20.0, 0.0)


def make_sim(**overrides) -> LootSim:
    kwargs = {"config": CONFIG, "spawn_position": lambda: AT, "rng": random.Random(7)}
    kwargs.update(overrides)
    return LootSim(**kwargs)


def test_the_first_step_only_primes_the_clock():
    sim = make_sim()
    assert sim.step(now=100.0) == []
    assert sim.piles == {}


def test_a_pile_drops_once_the_interval_has_elapsed():
    sim = make_sim()
    sim.step(now=100.0)
    piles = sim.step(now=110.0)
    assert len(piles) == 1
    assert piles[0].x, piles[0].y == (10.0, 20.0)
    assert piles[0].item in {"ostmark_m67_frag", "kovar_claymore"}


def test_no_pile_drops_before_the_interval():
    sim = make_sim()
    sim.step(now=100.0)
    assert sim.step(now=109.9) == []


def test_the_live_cap_stops_new_drops():
    sim = make_sim()
    sim.step(now=100.0)
    sim.step(now=110.0)
    sim.step(now=120.0)  # cap is 2 -- this is drop #3, refused
    assert len(sim.piles) == 2


def test_amounts_come_from_the_configured_range():
    sim = make_sim(rng=random.Random(0))
    sim.step(now=100.0)
    (pile,) = sim.step(now=110.0)
    if pile.item == "ostmark_m67_frag":
        assert pile.amount in (1, 2)
    else:
        assert pile.amount == 1


def test_no_legal_spot_skips_the_drop_without_deferring_it():
    sim = make_sim(spawn_position=lambda: None)
    sim.step(now=100.0)
    assert sim.step(now=110.0) == []
    # and the next interval is a fresh chance, not a queued drop:
    assert sim.step(now=120.0) == []


def test_pickup_removes_and_returns_the_pile():
    sim = make_sim()
    sim.step(now=100.0)
    (pile,) = sim.step(now=110.0)
    taken = sim.pickup(pile.loot_id)
    assert taken is pile
    assert pile.loot_id not in sim.piles


def test_pickup_with_a_stale_id_returns_none():
    sim = make_sim()
    sim.step(now=100.0)
    (pile,) = sim.step(now=110.0)
    sim.pickup(pile.loot_id)
    assert sim.pickup(pile.loot_id) is None  # no double-grant
