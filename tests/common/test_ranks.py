"""RankLadder math (Phase 4.1): threshold lookup, next-rank queries, and
the spoken promotion phrasing. The ladder is the input to every rank-up
announcement, so boundary behavior is the whole test surface here.
"""
from __future__ import annotations

import pytest

from iron_front.common.ranks import Rank, RankLadder, promotion_message

LADDER = RankLadder(
    [
        Rank("Recruit", 0),
        Rank("Private", 500),
        Rank("Corporal", 1500),
        Rank("General", 27500),
    ]
)


def test_rank_for_at_each_threshold_and_between():
    assert LADDER.rank_for(0).name == "Recruit"
    assert LADDER.rank_for(499).name == "Recruit"
    assert LADDER.rank_for(500).name == "Private"
    assert LADDER.rank_for(1499).name == "Private"
    assert LADDER.rank_for(1500).name == "Corporal"


def test_rank_for_clamps_high_and_low():
    assert LADDER.rank_for(10**9).name == "General"
    assert LADDER.rank_for(-100).name == "Recruit"


def test_next_rank_sits_above_current_xp():
    assert LADDER.next_rank(0).name == "Private"
    assert LADDER.next_rank(500).name == "Corporal"  # ON a threshold: next, not self
    assert LADDER.next_rank(499).name == "Private"
    assert LADDER.next_rank(27500) is None


def test_xp_to_next_counts_down_and_dries_up():
    assert LADDER.xp_to_next(0) == 500
    assert LADDER.xp_to_next(499) == 1
    assert LADDER.xp_to_next(1500) == 26000
    assert LADDER.xp_to_next(27500) is None


def test_ladder_is_sorted_regardless_of_authoring_order():
    scrambled = RankLadder([Rank("General", 27500), Rank("Recruit", 0), Rank("Private", 500)])
    assert scrambled.rank_for(600).name == "Private"
    assert scrambled.next_rank(600).name == "General"


def test_empty_ladder_is_refused():
    with pytest.raises(ValueError, match="at least one rank"):
        RankLadder([])


def test_promotion_message_phrasing():
    assert promotion_message(Rank("Staff Sergeant", 5000)) == "Promoted to Staff Sergeant."
