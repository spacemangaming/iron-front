"""SquadManager state rules (Phase 4.3, ported from CoD server/teams.py):
create/invite/accept/decline/leave/kick/disband, the 6-member cap, and
leadership succession. Pure logic -- no server, no Postgres.
"""
from __future__ import annotations

import pytest

from iron_front.server.squads import MAX_MEMBERS, SquadError, SquadManager


@pytest.fixture
def squads() -> SquadManager:
    manager = SquadManager()
    manager.set_name_lookup(lambda eid: f"player{eid}")
    return manager


def test_create_makes_the_leader_the_first_member(squads):
    squad = squads.create(1, "Alpha")
    assert squad.leader_id == 1
    assert squad.member_list() == [1]
    assert squads.squad_of(1) is squad


def test_create_rejects_empty_and_duplicate_membership(squads):
    with pytest.raises(SquadError, match="Give the squad a name"):
        squads.create(1, "   ")
    squads.create(1, "Alpha")
    with pytest.raises(SquadError, match="already in a squad"):
        squads.create(1, "Bravo")


def test_invite_then_accept_adds_the_member(squads):
    squad = squads.create(1, "Alpha")
    invited_squad, target = squads.invite(squad.squad_id, 1, 2)
    assert invited_squad is squad and target == 2
    assert 2 in squad.invites
    assert squads.squad_of(2) is None  # not a member until accepted

    joined = squads.accept(2)
    assert joined is squad
    assert squad.member_list() == [1, 2]  # join order preserved


def test_accept_without_invite_is_refused(squads):
    with pytest.raises(SquadError, match="no pending squad invite"):
        squads.accept(9)


def test_accept_while_already_in_a_squad_is_refused(squads):
    squads.create(1, "Alpha")
    other = squads.create(2, "Bravo")
    squads.invite(other.squad_id, 2, 3)
    squads.accept(3)
    with pytest.raises(SquadError, match="already in a squad"):
        squads.accept(3)


def test_invite_errors_name_the_blocker(squads):
    squad = squads.create(1, "Alpha")
    squads.create(2, "Bravo")
    with pytest.raises(SquadError, match="your own squad"):
        squads.invite(squad.squad_id, 1, 1)
    with pytest.raises(SquadError, match="Only the squad leader"):
        squads.invite(squad.squad_id, 99, 2)
    with pytest.raises(SquadError, match="player2 is already in a squad"):
        squads.invite(squad.squad_id, 1, 2)
    # "Not online" is the server's check (manager has no online concept):
    # a manager-level invite of an unknown id is simply allowed through.


def test_invite_twice_then_accept_once(squads):
    squad = squads.create(1, "Alpha")
    squads.invite(squad.squad_id, 1, 2)
    squads.invite(squad.squad_id, 1, 2)  # idempotent: still one pending entry
    squads.accept(2)
    with pytest.raises(SquadError, match="already in a squad"):
        squads.accept(2)


def test_decline_clears_the_invite_and_tells_the_leader_who(squads):
    squad = squads.create(1, "Alpha")
    squads.invite(squad.squad_id, 1, 2)
    assert squads.decline(2) is squad
    with pytest.raises(SquadError, match="no pending"):
        squads.decline(2)


def test_squad_fills_at_six_and_stays_there(squads):
    squad = squads.create(1, "Alpha")
    for member_id in range(2, MAX_MEMBERS + 1):
        squads.invite(squad.squad_id, 1, member_id)
        squads.accept(member_id)
    assert squad.is_full()
    with pytest.raises(SquadError, match="The squad is full"):
        squads.invite(squad.squad_id, 1, 99)


def test_invite_accepted_after_the_squad_filled_is_refused(squads):
    """Invite lands while there's room, the squad fills first, the
    invitee presses accept -- the refusal is the accept-side race the
    invite-side cap can't catch."""
    squad = squads.create(1, "Alpha")
    squads.invite(squad.squad_id, 1, 99)  # pending while there's room
    for member_id in range(2, MAX_MEMBERS + 1):
        squads.invite(squad.squad_id, 1, member_id)
        squads.accept(member_id)
    with pytest.raises(SquadError, match="filled up"):
        squads.accept(99)
    assert 99 not in squad.invites  # consumed, not left dangling


def test_member_leaving_announces_nothing_to_a_dead_squad(squads):
    squad = squads.create(1, "Alpha")
    outcome = squads.leave(1)
    assert outcome.squad_disbanded
    assert squads.squad(1 - 1 + squad.squad_id) is None or squads.squad(squad.squad_id) is None


def test_leader_leaving_passes_leadership_to_next_joined(squads):
    squad = squads.create(1, "Alpha")
    for member_id in (2, 3):
        squads.invite(squad.squad_id, 1, member_id)
        squads.accept(member_id)

    outcome = squads.leave(1)  # leader walks
    assert outcome.new_leader_id == 2  # first remaining in join order
    assert squad.leader_id == 2
    assert squads.squad_of(1) is None


def test_last_member_leaving_disbands(squads):
    squad = squads.create(1, "Alpha")
    squads.invite(squad.squad_id, 1, 2)
    squads.accept(2)
    squads.leave(2)
    outcome = squads.leave(1)
    assert outcome.squad_disbanded
    assert squads.squad(squad.squad_id) is None


def test_kick_is_leader_only_and_removes_the_target(squads):
    squad = squads.create(1, "Alpha")
    squads.invite(squad.squad_id, 1, 2)
    squads.accept(2)
    with pytest.raises(SquadError, match="Only the squad leader"):
        squads.kick(squad.squad_id, 2, 1)
    outcome = squads.kick(squad.squad_id, 1, 2)
    assert outcome.departed_id == 2
    assert outcome.reason == "kicked"
    assert 2 not in squad.members
    assert squads.squad_of(2) is None


def test_kick_yourself_is_redirected_to_leave(squads):
    squad = squads.create(1, "Alpha")
    with pytest.raises(SquadError, match="Use leave"):
        squads.kick(squad.squad_id, 1, 1)


def test_kick_someone_not_in_the_squad_names_them(squads):
    squads.create(1, "Alpha")
    with pytest.raises(SquadError, match="player5 is not in the squad"):
        squads.kick(squads.squads()[0].squad_id, 1, 5)


def test_leave_without_a_squad_is_a_spoken_refusal(squads):
    with pytest.raises(SquadError, match="not in a squad"):
        squads.leave(4)


def test_remove_player_cleans_up_a_dropped_connection(squads):
    squad = squads.create(1, "Alpha")
    squads.invite(squad.squad_id, 1, 2)
    squads.accept(2)
    outcome = squads.remove_player(2)
    assert outcome is not None and outcome.reason == "disconnected"
    assert squads.squad_of(2) is None
    assert squads.remove_player(2) is None  # idempotent
    assert squad.member_list() == [1]


def test_disband_clears_every_member(squads):
    squad = squads.create(1, "Alpha")
    squads.invite(squad.squad_id, 1, 2)
    squads.accept(2)
    disbanded = squads.disband(squad.squad_id, 1)
    assert disbanded is squad
    assert squads.squad_of(1) is None and squads.squad_of(2) is None
    assert squads.squad(squad.squad_id) is None


def test_disband_is_leader_only(squads):
    squad = squads.create(1, "Alpha")
    with pytest.raises(SquadError, match="Only the squad leader"):
        squads.disband(squad.squad_id, 42)
