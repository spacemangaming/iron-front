"""Server-side staff wiring (Phase 5): permission gates, escalation,
mandatory audit, freeze/mute/invisible/spectate effects, chat logging."""
from __future__ import annotations

import uuid
from typing import ClassVar

import pytest

from iron_front.common.protocol import Announce, Intent
from iron_front.server.main import Server
from iron_front.server.staff import StaffProfile


@pytest.fixture
def server(monkeypatch) -> Server:
    server = Server()
    captured: list[tuple[int, Announce]] = []

    async def fake_send(entity_id: int, announce: Announce) -> None:
        captured.append((entity_id, announce))

    monkeypatch.setattr(server, "_send_announce", fake_send)
    server._captured_announces = captured  # type: ignore[attr-defined]

    audit_log: list[tuple] = []

    async def fake_audit(actor, action, reason, target_entity_id=None):
        audit_log.append((actor.entity_id, action, reason, target_entity_id))
        return True

    server._audit = fake_audit  # type: ignore[method-assign]
    server.audit_log = audit_log  # type: ignore[attr-defined]
    return server


def texts_to(entity_id: int, server: Server) -> list[str]:
    return [a.text for target, a in server._captured_announces if target == entity_id]  # type: ignore[attr-defined]


def make_staff(server: Server, entity_id: int, level: int, permissions: frozenset):
    import uuid as uuid_mod

    player_id = str(uuid_mod.uuid4())
    server.world.entities[entity_id].player_id = player_id
    server.staff[entity_id] = StaffProfile(
        player_id=player_id, level=level, permissions=permissions
    )


KICK = frozenset({"kick"})
MUTE = frozenset({"mute"})


async def test_kick_requires_the_permission(server: Server):
    cop = server.world.spawn(username="cop")
    server.world.spawn(username="crook")
    make_staff(server, cop.entity_id, 0, frozenset())

    await server._handle_staff(
        cop.entity_id, Intent(kind="staff", data={"action": "kick", "target": "crook"})
    )

    assert "You don't have that power." in texts_to(cop.entity_id, server)
    assert not server.audit_log  # type: ignore[attr-defined]


async def test_kick_audits_and_closes_the_target(server: Server):
    cop = server.world.spawn(username="cop")
    crook = server.world.spawn(username="crook")
    make_staff(server, cop.entity_id, 10, KICK)
    server.clients[crook.entity_id] = FakeConnection()

    await server._handle_staff(
        cop.entity_id,
        Intent(kind="staff", data={"action": "kick", "target": "crook", "reason": "griefing"}),
    )

    assert ("You have been kicked. Reason: griefing" in texts_to(crook.entity_id, server))
    assert server.audit_log[0][1] == "kick"  # type: ignore[attr-defined]
    assert server.clients[crook.entity_id].closed  # type: ignore[union-attr]


async def test_equal_levels_cannot_moderate_each_other(server: Server):
    mod_a = server.world.spawn(username="moda")
    mod_b = server.world.spawn(username="modb")
    make_staff(server, mod_a.entity_id, 10, KICK)
    make_staff(server, mod_b.entity_id, 10, KICK)

    await server._handle_staff(
        mod_a.entity_id, Intent(kind="staff", data={"action": "kick", "target": "modb"})
    )

    assert "below your staff level" in texts_to(mod_a.entity_id, server)[-1]
    assert not server.audit_log  # type: ignore[attr-defined]


async def test_unknown_target_is_spoken(server: Server):
    cop = server.world.spawn(username="cop")
    make_staff(server, cop.entity_id, 10, KICK)
    await server._handle_staff(
        cop.entity_id, Intent(kind="staff", data={"action": "kick", "target": "ghost"})
    )
    assert "No such player online." in texts_to(cop.entity_id, server)


async def test_audit_failure_refuses_the_action(server: Server, monkeypatch):
    cop = server.world.spawn(username="cop")
    server.world.spawn(username="crook")
    make_staff(server, cop.entity_id, 10, KICK)

    async def broken_audit(*args, **kwargs):
        return False

    monkeypatch.setattr(server, "_audit", broken_audit)
    await server._handle_staff(
        cop.entity_id,
        Intent(kind="staff", data={"action": "kick", "target": "crook", "reason": "x"}),
    )
    assert "Staff system unavailable" in texts_to(cop.entity_id, server)[-1]
    assert not server.audit_log  # type: ignore[attr-defined]


class FakeConnection:
    """Stands in for a Connection in tests: closed-ness is what kick and
    ban are asserted on."""

    def __init__(self) -> None:
        self.closed = False

    async def send(self, message) -> None:
        pass

    def close(self) -> None:
        self.closed = True


async def test_freeze_blocks_movement_only(server: Server):
    cop = server.world.spawn(username="cop")
    crook = server.world.spawn(username="crook")
    make_staff(server, cop.entity_id, 10, frozenset({"freeze"}))

    await server._handle_staff(
        cop.entity_id, Intent(kind="staff", data={"action": "freeze", "target": "crook"})
    )
    assert crook.entity_id in server.frozen

    from iron_front.server.entity import EntityState

    crook.state = EntityState.ALIVE
    spawn_position = (crook.x, crook.y)
    await server.handle_intent(
        crook.entity_id, Intent(kind="move", data={"dx": 1.0, "dy": 0.0})
    )
    assert (crook.x, crook.y) == spawn_position  # frozen: the move never applied
    # chat still works frozen: send one (cop must be on the channel to hear it)
    server.chat_channels[cop.entity_id] = "en"
    await server._handle_chat(
        crook.entity_id, Intent(kind="chat", data={"scope": "global", "text": "still here"})
    )
    assert any("still here" in t for t in texts_to(cop.entity_id, server))


async def test_mute_blocks_chat_with_time_remaining(server: Server):
    import time as time_mod

    cop = server.world.spawn(username="cop")
    loud = server.world.spawn(username="loud")
    make_staff(server, cop.entity_id, 10, MUTE)
    await server._handle_staff(
        cop.entity_id,
        Intent(kind="staff", data={"action": "mute", "target": "loud", "minutes": 5}),
    )
    assert loud.entity_id in server.muted_until
    server.muted_until[loud.entity_id] = time_mod.monotonic() + 120

    await server._handle_chat(
        loud.entity_id, Intent(kind="chat", data={"scope": "global", "text": "let me speak"})
    )
    assert any("muted for another" in t for t in texts_to(loud.entity_id, server))


async def test_invisible_hides_from_other_deltas(server: Server):
    ghost_admin = server.world.spawn(username="ghost")
    watcher = server.world.spawn(username="watcher")
    make_staff(server, ghost_admin.entity_id, 20, frozenset({"invisible"}))
    server.interest.rebuild(server.world.entities.values())  # no tick loop in tests

    await server._handle_staff(
        ghost_admin.entity_id, Intent(kind="staff", data={"action": "invisible"})
    )
    visible = {e.entity_id for e in server._visible_entities(watcher)}
    assert ghost_admin.entity_id not in visible
    # ...but you always see yourself
    visible_own = {e.entity_id for e in server._visible_entities(ghost_admin)}
    assert ghost_admin.entity_id in visible_own


async def test_spectate_borrows_the_target_viewpoint(server: Server):
    mod = server.world.spawn(username="mod")
    far_player = server.world.spawn(username="far")
    make_staff(server, mod.entity_id, 10, frozenset({"spectate"}))
    server.interest.rebuild(server.world.entities.values())
    far_player.x += 500.0  # far outside interest range
    server.interest.rebuild(server.world.entities.values())

    await server._handle_staff(
        mod.entity_id, Intent(kind="staff", data={"action": "spectate", "target": "far"})
    )

    visible = {e.entity_id for e in server._visible_entities(mod)}
    assert far_player.entity_id in visible  # seen through the target's eyes
    # anchor-based delta filtering (smoke/vehicles/loot) uses the target too


async def test_ban_requires_a_reason_and_confirmation(server: Server):
    admin = server.world.spawn(username="admin")
    server.world.spawn(username="crook")
    make_staff(server, admin.entity_id, 20, frozenset({"ban"}))

    await server._handle_staff(
        admin.entity_id, Intent(kind="staff", data={"action": "ban", "target": "crook"})
    )
    assert "A ban needs a reason." in texts_to(admin.entity_id, server)

    await server._handle_staff(
        admin.entity_id,
        Intent(kind="staff", data={"action": "ban", "target": "crook", "reason": "cheating"}),
    )
    assert "repeat the command" in texts_to(admin.entity_id, server)[-1]
    assert not server.audit_log  # type: ignore[attr-defined]


async def test_permaban_with_confirmation_audits(server: Server):
    admin = server.world.spawn(username="admin")
    crook = server.world.spawn(username="crook")
    crook.player_id = "33333333-3333-3333-3333-333333333333"
    make_staff(server, admin.entity_id, 20, frozenset({"ban"}))
    server.clients[crook.entity_id] = FakeConnection()

    import iron_front.server.main as main_mod

    class FakeRepo:
        def __init__(self, session) -> None:
            pass

        async def add_ban_mute(self, *args, **kwargs):
            FakeRepo.bans.append(args)

    FakeRepo.bans = []

    class FakeSessionCtx:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *args):
            return False

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(main_mod, "async_session", lambda: FakeSessionCtx())
    monkeypatch.setattr(main_mod, "StaffRepo", lambda session: FakeRepo(session))
    try:
        await server._handle_staff(
            admin.entity_id,
            Intent(
                kind="staff",
                data={"action": "ban", "target": "crook", "reason": "cheating", "confirm": True},
            ),
        )
    finally:
        monkeypatch.undo()

    assert "You have been permanently banned" in " ".join(texts_to(crook.entity_id, server))
    assert server.audit_log[0][1] == "permaban"  # type: ignore[attr-defined]
    assert FakeRepo.bans  # the mute/ban row write was attempted


async def test_chat_log_feeds_report_context(server: Server, monkeypatch):
    import uuid as uuid_mod

    import iron_front.server.main as main_mod

    captured: dict = {}

    class FakeRepo:
        def __init__(self, session) -> None:
            pass

        async def add_report(self, reporter, target, reason, context):
            captured.update(
                {"reporter": reporter, "target": target, "reason": reason, "context": context}
            )

    class FakeSessionCtx:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(main_mod, "async_session", lambda: FakeSessionCtx())
    monkeypatch.setattr(main_mod, "StaffRepo", lambda session: FakeRepo(session))

    reporter = server.world.spawn(username="rep")
    target = server.world.spawn(username="naughty")
    reporter.player_id = str(uuid_mod.uuid4())
    target.player_id = str(uuid_mod.uuid4())
    await server._handle_chat(
        target.entity_id, Intent(kind="chat", data={"scope": "global", "text": "buy gold"})
    )
    await server._handle_staff(
        reporter.entity_id,
        Intent(
            kind="staff",
            data={"action": "report", "target": "naughty", "reason": "spamming"},
        ),
    )
    assert any("Report filed." in line for line in texts_to(reporter.entity_id, server))
    assert captured["reason"] == "spamming"
    assert any("buy gold" in line[2] for line in captured["context"]["chat"])


# -- roles_manage surfaces (5.1) ------------------------------------------

class FakeRolesRepo:
    """Stateful enough for setrole/setoverride: class-level state because
    the handler opens a fresh session per call and _refresh_staff_profile
    re-reads the profile through a second StaffRepo instance."""

    assignments: ClassVar[dict] = {}
    overrides: ClassVar[dict] = {}
    seeds: ClassVar[list] = []

    ROLE_PERMS: ClassVar[dict] = {
        "moderator": (10, ["kick", "mute", "warn", "freeze", "spectate", "reports_view", "temp_ban", "staff_chat"]),
        "player": (0, []),
    }

    def __init__(self, session) -> None:
        pass

    async def set_role(self, player_id, role_id) -> None:
        FakeRolesRepo.assignments[str(player_id)] = role_id

    async def set_override(self, player_id, permission, granted) -> None:
        FakeRolesRepo.overrides[(str(player_id), permission)] = granted

    async def profile(self, player_id):
        role_id = FakeRolesRepo.assignments.get(str(player_id), "player")
        level, perms = FakeRolesRepo.ROLE_PERMS.get(role_id, (0, []))
        grants = {p for (pid, p), g in FakeRolesRepo.overrides.items() if pid == str(player_id) and g}
        revocations = {p for (pid, p), g in FakeRolesRepo.overrides.items() if pid == str(player_id) and not g}
        return (role_id, level, list(perms), grants, revocations)

    async def seed_roles(self, roles) -> None:
        FakeRolesRepo.seeds.append(list(roles))


class FakeSessionCtx:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *args):
        return False


def _patch_roles_repo(monkeypatch):
    import iron_front.server.main as main_mod

    monkeypatch.setattr(main_mod, "async_session", lambda: FakeSessionCtx())
    monkeypatch.setattr(main_mod, "StaffRepo", lambda session: FakeRolesRepo(session))


async def test_setrole_updates_the_live_profile(server: Server, monkeypatch):
    owner = server.world.spawn(username="owner")
    player = server.world.spawn(username="newbie")
    player.player_id = str(uuid.uuid4())
    make_staff(server, owner.entity_id, 30, frozenset({"roles_manage"}))
    _patch_roles_repo(monkeypatch)

    await server._handle_staff(
        owner.entity_id,
        Intent(kind="staff", data={"action": "setrole", "target": "newbie", "role": "moderator"}),
    )

    assert "Role set." in " ".join(texts_to(owner.entity_id, server))
    profile = server.staff[player.entity_id]
    assert (profile.role_id, profile.level) == ("moderator", 10)
    assert profile.has("mute")


async def test_setrole_refuses_your_own_level(server: Server, monkeypatch):
    owner = server.world.spawn(username="owner")
    server.world.spawn(username="newbie")
    make_staff(server, owner.entity_id, 30, frozenset({"roles_manage"}))  # gate fires before any DB touch
    _patch_roles_repo(monkeypatch)

    await server._handle_staff(
        owner.entity_id,
        Intent(kind="staff", data={"action": "setrole", "target": "newbie", "role": "owner"}),
    )

    assert "You can only grant roles below your own staff level." in " ".join(
        texts_to(owner.entity_id, server)
    )


async def test_setoverride_updates_the_live_profile(server: Server, monkeypatch):
    owner = server.world.spawn(username="owner")
    player = server.world.spawn(username="newbie")
    player.player_id = str(uuid.uuid4())
    make_staff(server, owner.entity_id, 30, frozenset({"roles_manage"}))
    _patch_roles_repo(monkeypatch)

    await server._handle_staff(
        owner.entity_id,
        Intent(
            kind="staff",
            data={"action": "setoverride", "target": "newbie", "permission": "kick", "granted": True},
        ),
    )
    profile = server.staff[player.entity_id]
    assert profile.has("kick")  # granted above the player role's empty set

    await server._handle_staff(
        owner.entity_id,
        Intent(
            kind="staff",
            data={"action": "setoverride", "target": "newbie", "permission": "kick", "granted": None},
        ),
    )
    assert not server.staff[player.entity_id].has("kick")


async def test_role_seed_is_best_effort(server: Server, monkeypatch):
    FakeRolesRepo.seeds.clear()
    _patch_roles_repo(monkeypatch)
    await server._seed_staff_roles()
    assert FakeRolesRepo.seeds, "the catalog was handed to the repo"
    ids = [role_id for role_id, _, _, _ in FakeRolesRepo.seeds[0]]
    assert "player" in ids

    class BrokenCtx:
        async def __aenter__(self):
            raise RuntimeError("db down")

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr("iron_front.server.main.async_session", lambda: BrokenCtx())
    await server._seed_staff_roles()  # must not raise


# -- serverupdate (6.3: owner-triggered restart with update) ---------------


async def test_serverupdate_needs_the_permission_and_confirm(server: Server, monkeypatch):
    import iron_front.server.main as main_mod

    monkeypatch.setattr(main_mod, "ServerUpdateConfig", ServerUpdateConfigStub)

    mod = server.world.spawn(username="mod")
    server.world.spawn(username="player1")
    make_staff(server, mod.entity_id, 10, frozenset({"kick"}))

    await server._handle_staff(mod.entity_id, Intent(kind="staff", data={"action": "serverupdate"}))
    assert "You don't have that power." in " ".join(texts_to(mod.entity_id, server))

    owner = server.world.spawn(username="owner")
    make_staff(server, owner.entity_id, 30, frozenset({"server_update"}))
    await server._handle_staff(
        owner.entity_id, Intent(kind="staff", data={"action": "serverupdate"})
    )
    assert "confirm" in " ".join(texts_to(owner.entity_id, server))


async def test_serverupdate_announces_and_runs_the_flow(server: Server, monkeypatch):
    import iron_front.server.main as main_mod

    owner = server.world.spawn(username="owner")
    bystander = server.world.spawn(username="bystander")
    server.clients[bystander.entity_id] = FakeConnection()  # announce_all goes through clients
    make_staff(server, owner.entity_id, 30, frozenset({"server_update"}))

    calls: list[dict] = []

    def fake_flow(config, narrate, target_dir=None, before_restart=None):
        calls.append({"config": config, "narrate": narrate})
        return False  # simulated: nothing newer on the host

    monkeypatch.setattr(main_mod, "run_server_update_flow", fake_flow)
    monkeypatch.setattr(main_mod, "ServerUpdateConfig", ServerUpdateConfigStub)

    await server._handle_staff(
        owner.entity_id,
        Intent(kind="staff", data={"action": "serverupdate", "confirm": True}),
    )

    assert len(calls) == 1
    # everyone was told the server is restarting before the flow ran
    assert "updating and will restart" in " ".join(texts_to(bystander.entity_id, server))
    # and the failure path told everyone it stayed up
    assert "failed" in " ".join(texts_to(bystander.entity_id, server))


class ServerUpdateConfigStub:
    """Just enough config for the staff action: from_env() because the
    action reads the environment like the real config does."""

    base_url = "https://updates.example.com"

    @classmethod
    def from_env(cls, environ=None):
        return cls()


async def test_serverupdate_without_a_configured_host_refuses(server: Server, monkeypatch):
    import iron_front.server.main as main_mod

    owner = server.world.spawn(username="owner")
    make_staff(server, owner.entity_id, 30, frozenset({"server_update"}))

    class NoHostConfig:
        base_url = ""

        @classmethod
        def from_env(cls, environ=None):
            return cls()

    monkeypatch.setattr(main_mod, "ServerUpdateConfig", NoHostConfig)
    await server._handle_staff(
        owner.entity_id,
        Intent(kind="staff", data={"action": "serverupdate", "confirm": True}),
    )
    assert "No update host is configured" in " ".join(texts_to(owner.entity_id, server))


# -- ops intents (6.7: metrics, player list, broadcast) ---------------------


async def test_ops_metrics_need_reports_view(server: Server):
    player = server.world.spawn(username="player")
    player.player_id = str(uuid.uuid4())
    await server._handle_ops(player.entity_id, Intent(kind="ops", data={"action": "metrics"}))
    results = [a.data for eid, a in server._captured_announces if eid == player.entity_id]  # type: ignore[attr-defined]
    assert any(r.get("ok") is False for r in results if isinstance(r, dict))

    mod = server.world.spawn(username="mod")
    make_staff(server, mod.entity_id, 10, frozenset({"reports_view"}))
    await server._handle_ops(mod.entity_id, Intent(kind="ops", data={"action": "metrics"}))
    results = [a.data for eid, a in server._captured_announces if eid == mod.entity_id]  # type: ignore[attr-defined]
    metrics = [r["metrics"] for r in results if isinstance(r, dict) and r.get("action") == "metrics"]
    assert metrics and metrics[-1]["players_online"] == 2
    assert "uptime_s" in metrics[-1]


async def test_ops_players_lists_staff_roles_and_freezes(server: Server):
    watcher = server.world.spawn(username="watcher")
    crook = server.world.spawn(username="crook")
    crook.player_id = str(uuid.uuid4())
    make_staff(server, watcher.entity_id, 10, frozenset({"reports_view"}))
    server.frozen.add(crook.entity_id)

    await server._handle_ops(watcher.entity_id, Intent(kind="ops", data={"action": "players"}))
    results = [a.data for eid, a in server._captured_announces if eid == watcher.entity_id]  # type: ignore[attr-defined]
    rows = [r["players"] for r in results if isinstance(r, dict) and r.get("action") == "players"]
    by_name = {row["username"]: row for row in rows[-1]}
    assert by_name["crook"]["frozen"] is True
    assert by_name["watcher"]["role"] == "Player"  # no profile cache = plain player


async def test_ops_announce_broadcasts_and_audits(server: Server, monkeypatch):

    admin = server.world.spawn(username="admin")
    listener = server.world.spawn(username="listener")
    server.clients[listener.entity_id] = FakeConnection()
    make_staff(server, admin.entity_id, 20, frozenset({"broadcast"}))

    await server._handle_ops(
        admin.entity_id, Intent(kind="ops", data={"action": "announce", "text": "Restart in five minutes."})
    )
    assert "Server announcement: Restart in five minutes." in " ".join(
        texts_to(listener.entity_id, server)
    )
    assert server.audit_log[0][1] == "broadcast"  # type: ignore[attr-defined]

    # without the permission the text never reaches anyone
    bystander = server.world.spawn(username="bystander")
    await server._handle_ops(
        bystander.entity_id, Intent(kind="ops", data={"action": "announce", "text": "spam"})
    )
    results = [a.data for eid, a in server._captured_announces if eid == bystander.entity_id]  # type: ignore[attr-defined]
    assert any("You don't have that power." in str(r.get("errors")) for r in results if isinstance(r, dict))
    assert server.audit_log[0][1] == "broadcast"  # no second audit row


async def test_ops_announce_requires_text(server: Server):
    admin = server.world.spawn(username="admin")
    make_staff(server, admin.entity_id, 20, frozenset({"broadcast"}))
    await server._handle_ops(admin.entity_id, Intent(kind="ops", data={"action": "announce", "text": "  "}))
    results = [a.data for eid, a in server._captured_announces if eid == admin.entity_id]  # type: ignore[attr-defined]
    assert any("needs text" in str(r.get("errors")) for r in results if isinstance(r, dict))
