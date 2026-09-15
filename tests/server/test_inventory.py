"""Inventory unit tests (Phase 4.2) -- ported semantics from ZHA's
utils/inventory.py: a counted dict that never goes negative."""
from __future__ import annotations

import pytest

from iron_front.server.inventory import Inventory


def test_a_fresh_inventory_counts_nothing():
    inv = Inventory()
    assert inv.count("ostmark_m67_frag") == 0
    assert inv.snapshot() == {}


def test_give_accumulates_and_returns_the_new_count():
    inv = Inventory()
    assert inv.give("ostmark_m67_frag", 2) == 2
    assert inv.give("ostmark_m67_frag", 1) == 3
    assert inv.count("ostmark_m67_frag") == 3


def test_take_spends_and_deletes_the_entry_at_zero():
    inv = Inventory(counts={"kovar_claymore": 2})
    assert inv.take("kovar_claymore") is True
    assert inv.count("kovar_claymore") == 1
    assert inv.take("kovar_claymore") is True
    assert "kovar_claymore" not in inv.counts  # no zero-count ghosts


def test_take_refuses_rather_than_clamping_negative():
    inv = Inventory(counts={"ostmark_m67_frag": 1})
    assert inv.take("ostmark_m67_frag", 2) is False
    assert inv.count("ostmark_m67_frag") == 1  # unchanged


def test_take_on_an_unknown_item_is_a_refusal():
    assert Inventory().take("voss_m18_smoke") is False


def test_zero_or_negative_amounts_are_programmer_errors():
    inv = Inventory()
    with pytest.raises(ValueError):
        inv.give("ostmark_m67_frag", 0)
    with pytest.raises(ValueError):
        inv.take("ostmark_m67_frag", -1)


def test_reseed_replaces_rather_than_tops_up():
    inv = Inventory(counts={"ostmark_m67_frag": 1, "kovar_claymore": 3})
    inv.reseed({"ostmark_m67_frag": 2})
    assert inv.snapshot() == {"ostmark_m67_frag": 2}


def test_snapshot_is_a_copy():
    inv = Inventory(counts={"ostmark_m67_frag": 1})
    snapshot = inv.snapshot()
    snapshot["kovar_claymore"] = 9
    assert inv.count("kovar_claymore") == 0
