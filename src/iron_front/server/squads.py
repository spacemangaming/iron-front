"""Squads (Phase 4.3): small per-session parties with a leader, an invite
flow, and a chat scope that reaches only each other.

README §4 also names squad mates as the canonical "explicitly tracked"
interest exception, and server/main.py unions them into each member's
visible set -- hearing where your squad is, on demand (the status
hotkey) and continuously (their combat sounds), is what makes a squad
worth having in a game you navigate by ear.

Tier-1 scope decisions, deliberately:
  * Leader-only powers (invite/kick/disband). CoD's donor carries a
    per-right member list per power -- real value only appears with a
    rank system behind it, which is Phase 5's staff model, not this.
  * Session-scoped, in-memory. Squads re-form after a restart, like
    Battlefield squads; DB persistence lands with 4.2's presets so
    there's exactly one migration for both.
  * No shared tokens/economy. No economy exists yet to share.

Donor: CoD `server/teams.py` -- behaviour (members/leader/invites/kick/
max-members/broadcast) ported; its globals-lookup and timer plumbing and
its fortress/token attachments are not.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

MAX_MEMBERS = 6
"""CoD's donor caps teams at 6; a squad that big stops being audible as
one unit anyway."""


class SquadError(Exception):
    """A squad action was refused. The message is spoken straight to the
    actor, so it's written to be heard: short, in the player's voice,
    naming the actual blocker (\"Bob is already in a squad\", not
    \"error 4\")."""


@dataclass
class Squad:
    squad_id: int
    name: str
    leader_id: int
    members: dict[int, None] = field(default_factory=dict)
    """entity_id -> None. A dict, not a set, because join order is the
    leadership succession order and sets don't keep one."""
    invites: set[int] = field(default_factory=set)
    """entity ids with a pending, unaccepted invitation."""

    def member_list(self) -> list[int]:
        return list(self.members)

    def is_full(self) -> bool:
        return len(self.members) >= MAX_MEMBERS


@dataclass
class LeaveOutcome:
    """Everything the server needs to announce one member leaving (by
    choice, kick, or disconnect -- all the same bookkeeping)."""

    squad: Squad
    departed_id: int
    reason: str  # "left" | "kicked" | "disconnected"
    new_leader_id: int | None = None
    """Set when the departure forced a leadership transfer."""
    squad_disbanded: bool = False
    """Set when the squad emptied out -- nobody remains to tell."""


class SquadManager:
    """Every squad in this world. Pure state transitions -- no asyncio,
    no Announce objects -- so the rules are unit-testable and the server
    layer just turns results into speech."""

    def __init__(self) -> None:
        self._next_id = 1
        self._squads: dict[int, Squad] = {}
        self._squad_of: dict[int, int] = {}
        self._name_lookup: Callable[[int], str] | None = None

    def set_name_lookup(self, lookup: Callable[[int], str]) -> None:
        """Inject `entity_id -> display name` (used only to phrase error
        messages). The server wires this to its world; tests can stub it."""
        self._name_lookup = lookup

    def _name(self, entity_id: int) -> str:
        if self._name_lookup is not None:
            return self._name_lookup(entity_id)
        return f"player {entity_id}"

    # -- lookups ---------------------------------------------------------

    def squad_of(self, entity_id: int) -> Squad | None:
        squad_id = self._squad_of.get(entity_id)
        return self._squads.get(squad_id) if squad_id is not None else None

    def squad(self, squad_id: int) -> Squad | None:
        return self._squads.get(squad_id)

    def squads(self) -> list[Squad]:
        return list(self._squads.values())

    def _require_leader(self, squad_id: int, actor_id: int) -> Squad:
        squad = self._squads.get(squad_id)
        if squad is None:
            raise SquadError("No such squad.")
        if squad.leader_id != actor_id:
            raise SquadError("Only the squad leader can do that.")
        return squad

    # -- transitions -------------------------------------------------------

    def create(self, leader_id: int, name: str) -> Squad:
        name = name.strip()
        if not name:
            raise SquadError("Give the squad a name.")
        if self.squad_of(leader_id) is not None:
            raise SquadError("You are already in a squad.")
        squad = Squad(squad_id=self._next_id, name=name, leader_id=leader_id)
        squad.members[leader_id] = None
        self._squads[squad.squad_id] = squad
        self._squad_of[leader_id] = squad.squad_id
        self._next_id += 1
        return squad

    def disband(self, squad_id: int, actor_id: int) -> Squad:
        squad = self._require_leader(squad_id, actor_id)
        for member_id in squad.member_list():
            self._squad_of.pop(member_id, None)
        del self._squads[squad.squad_id]
        return squad

    def invite(self, squad_id: int, actor_id: int, target_id: int) -> tuple[Squad, int]:
        """Leader invites `target_id`. Returns (squad, target) so the
        server can announce to both sides."""
        squad = self._require_leader(squad_id, actor_id)
        if target_id == actor_id:
            raise SquadError("You are already in your own squad.")
        if target_id in squad.members:
            raise SquadError(f"{self._name(target_id)} is already in the squad.")
        if self.squad_of(target_id) is not None:
            raise SquadError(f"{self._name(target_id)} is already in a squad.")
        if squad.is_full():
            raise SquadError("The squad is full.")
        squad.invites.add(target_id)
        return squad, target_id

    def accept(self, target_id: int) -> Squad:
        if self.squad_of(target_id) is not None:
            raise SquadError("You are already in a squad.")
        squad = next((s for s in self._squads.values() if target_id in s.invites), None)
        if squad is None:
            raise SquadError("You have no pending squad invite.")
        if squad.is_full():
            squad.invites.discard(target_id)
            raise SquadError("The squad filled up before you accepted.")
        squad.invites.discard(target_id)
        squad.members[target_id] = None
        self._squad_of[target_id] = squad.squad_id
        return squad

    def decline(self, target_id: int) -> Squad:
        squad = next((s for s in self._squads.values() if target_id in s.invites), None)
        if squad is None:
            raise SquadError("You have no pending squad invite.")
        squad.invites.discard(target_id)
        return squad

    def kick(self, squad_id: int, actor_id: int, target_id: int) -> LeaveOutcome:
        squad = self._require_leader(squad_id, actor_id)
        if target_id == actor_id:
            raise SquadError("Use leave to leave your own squad.")
        if target_id not in squad.members:
            raise SquadError(f"{self._name(target_id)} is not in the squad.")
        return self._depart(squad, target_id, reason="kicked")

    def leave(self, entity_id: int, reason: str = "left") -> LeaveOutcome:
        squad = self.squad_of(entity_id)
        if squad is None:
            raise SquadError("You are not in a squad.")
        return self._depart(squad, entity_id, reason=reason)

    def remove_player(self, entity_id: int) -> LeaveOutcome | None:
        """Disconnect cleanup -- identical to leaving, so a dropped
        connection can't leave a zombie squad mate on everyone's roster."""
        if self.squad_of(entity_id) is None:
            return None
        return self.leave(entity_id, reason="disconnected")

    def _depart(self, squad: Squad, departed_id: int, reason: str) -> LeaveOutcome:
        squad.members.pop(departed_id, None)
        self._squad_of.pop(departed_id, None)
        outcome = LeaveOutcome(squad=squad, departed_id=departed_id, reason=reason)
        if not squad.members:
            # Last one out closes the door; nobody remains to announce to.
            self._squads.pop(squad.squad_id, None)
            outcome.squad_disbanded = True
            return outcome
        if squad.leader_id == departed_id:
            # Succession: the earliest remaining member in join order --
            # deterministic and easy to explain ("the first of us who
            # joined now leads").
            heir = squad.member_list()[0]
            squad.leader_id = heir
            outcome.new_leader_id = heir
        return outcome
