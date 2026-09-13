"""Rank-ladder math over XP (Phase 4.1, README §4a).

Pure and server-agnostic: the server awards XP and checks threshold
crossings, the client could render the same ladder later, and both need
identical answers -- so the ladder lives in common/ next to the other
shared math (rotation, smoke geometry). What makes a rank *mean* anything
-- the XP awards themselves -- is content (`content/ranks.json`'s
`kill_xp`), not this module.
"""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Rank:
    name: str
    xp: int
    """The XP total required to hold this rank."""


class RankLadder:
    """An ordered ladder of rank thresholds. `rank_for` is the only query
    anything gameplay-facing needs; `next_rank`/`xp_to_next` exist for
    the progress sentence in the stats readout."""

    def __init__(self, ranks: Sequence[Rank]) -> None:
        if not ranks:
            raise ValueError("a rank ladder needs at least one rank")
        self._ranks = sorted(ranks, key=lambda rank: rank.xp)
        self._thresholds = [rank.xp for rank in self._ranks]

    def __len__(self) -> int:
        return len(self._ranks)

    @property
    def top(self) -> Rank:
        return self._ranks[-1]

    def rank_for(self, xp: int) -> Rank:
        """The highest rank whose threshold `xp` has reached. Negative XP
        (shouldn't happen, but a hostile value shouldn't crash either)
        clamps to the bottom rank."""
        index = max(0, bisect_right(self._thresholds, xp) - 1)
        return self._ranks[index]

    def rank_index_for(self, xp: int) -> int:
        """The rank's zero-based rung (Phase 4.4) -- skills gate on "how
        far up the ladder" rather than re-deriving it from names."""
        return max(0, bisect_right(self._thresholds, xp) - 1)

    def index_of_rank(self, name: str) -> int | None:
        """A rank name's rung, or None for an unknown name (content
        validation's job to catch, not a runtime crash)."""
        for index, rank in enumerate(self._ranks):
            if rank.name == name:
                return index
        return None


    def next_rank(self, xp: int) -> Rank | None:
        """The next rank above `xp`'s, or None once the ladder is topped
        out -- callers decide what "no next rank" sounds like."""
        index = bisect_right(self._thresholds, xp)
        if index >= len(self._ranks):
            return None
        # On a threshold, bisect_right points *past* the current rank --
        # which is exactly "the next one up".
        return self._ranks[index]

    def xp_to_next(self, xp: int) -> int | None:
        """XP still needed for the next rank, or None at the top."""
        upcoming = self.next_rank(xp)
        if upcoming is None:
            return None
        return max(0, upcoming.xp - xp)


def promotion_message(new_rank: Rank) -> str:
    """What the server says when a threshold is crossed. One phrasing,
    here, so rank-ups read consistently everywhere they're announced."""
    return f"Promoted to {new_rank.name}."
