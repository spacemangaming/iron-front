"""Server-hosted content admin (replaces the wx weapon/vehicle editors,
2026-09-16): a small aiohttp app owned by `Server`, so a publish takes
effect in the live game immediately -- same as the old wx editor did,
just without a separate client, and reachable from any OS's browser.

Auth is fully independent of the game's NaCl-encrypted wire protocol: a
plain username/password form checked against `PlayerRepo.authenticate`
(argon2), then the same OWNER_USERNAMES-bootstrap-or-DB-role resolution
`Server._seed_staff_profile` does, gated on the `content_publish`
permission. Sessions are an in-memory token->info dict, not a DB table --
this is a small internal tool, not a product surface.

The validate/write/audit/reload sequence below is lifted from the old
`Server._handle_data_edit`/`_publish_vehicle` (removed) essentially
unchanged -- only the transport (JSON HTTP response instead of an
Announce over the game socket) is different.

Known limitation: plain HTTP, no TLS. Binds to 127.0.0.1 by default
(IRON_FRONT_ADMIN_HOST) specifically so exposing it beyond localhost is
an operator's deliberate choice, not the default.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from aiohttp import web

from iron_front.common.data_editor import test_drive_report, test_fire_report
from iron_front.server.content.loader import (
    ContentError,
    ContentRegistry,
    validate_vehicle_data,
    validate_weapon_data,
)
from iron_front.server.db.repo.players import PlayerRepo
from iron_front.server.db.repo.staff import StaffRepo
from iron_front.server.db.session import async_session
from iron_front.server.staff import StaffProfile, effective_permissions

if TYPE_CHECKING:
    from iron_front.server.main import Server

log = logging.getLogger("iron_front.server.web_admin")

STATIC_DIR = Path(__file__).resolve().parent / "web_admin_static"
SESSION_COOKIE = "iron_front_admin_session"
SESSION_TTL_SECONDS = 8 * 3600
ID_PATTERN = re.compile(r"[a-z0-9_]+")
_PUBLIC_PATHS = frozenset({"/", "/api/login", "/api/logout"})


@dataclass
class _Session:
    player_id: uuid.UUID
    username: str
    expires_at: float


async def _resolve_staff_profile(
    server: Server, player_id: uuid.UUID, username: str
) -> StaffProfile:
    """Same resolution `Server._seed_staff_profile` does (the
    OWNER_USERNAMES env bootstrap wins over the DB role) -- kept as a
    standalone copy rather than calling that method, since it's
    connection-shaped (writes `self.staff[entity_id]`) and there's no
    game entity for an HTTP session. Imports OWNER_USERNAMES lazily to
    avoid a module cycle (main.py imports this module to wire the
    admin server in)."""
    from iron_front.server.main import OWNER_USERNAMES

    profile = StaffProfile(player_id=str(player_id))
    roles = server.content.roles
    if username in OWNER_USERNAMES and "owner" in roles.roles:
        role = roles.roles["owner"]
        profile.role_id, profile.role_name, profile.level = role.id, role.name, role.level
        profile.permissions = effective_permissions(role, set(), set())
        return profile
    try:
        async with async_session() as session:
            role_id, _level, _role_permissions, grants, revocations = await StaffRepo(
                session
            ).profile(player_id)
        role = roles.roles.get(role_id)
        if role is not None:
            profile.role_id, profile.role_name, profile.level = role.id, role.name, role.level
            profile.permissions = effective_permissions(role, grants, revocations)
    except Exception:  # a DB hiccup yields a plain (powerless) profile
        log.exception("could not resolve staff profile for %s", username)
    return profile


async def _audit(player_id: uuid.UUID, action: str, reason: str) -> bool:
    """Mirrors `Server._audit`'s bool-returning wrapper -- False means
    the caller must refuse the action (an unauditable publish doesn't
    happen)."""
    try:
        async with async_session() as session:
            await StaffRepo(session).audit(player_id, action, reason, None)
        return True
    except Exception:  # noqa: BLE001
        return False


SESSION_KEY = web.RequestKey("session", _Session)


def create_web_admin_app(server: Server) -> web.Application:
    app = web.Application()
    sessions: dict[str, _Session] = {}

    async def _current_session(request: web.Request) -> _Session | None:
        token = request.cookies.get(SESSION_COOKIE)
        if token is None:
            return None
        session = sessions.get(token)
        if session is None or session.expires_at < time.time():
            sessions.pop(token, None)
            return None
        return session

    @web.middleware
    async def require_session(request: web.Request, handler):
        if request.path in _PUBLIC_PATHS or request.path.startswith("/static/"):
            return await handler(request)
        session = await _current_session(request)
        if session is None:
            return web.json_response({"ok": False, "errors": ["Not logged in."]}, status=401)
        request[SESSION_KEY] = session
        return await handler(request)

    app.middlewares.append(require_session)

    # -- pages --------------------------------------------------------

    async def index(_request: web.Request) -> web.StreamResponse:
        return web.FileResponse(STATIC_DIR / "index.html")

    # -- auth -----------------------------------------------------------

    async def login(request: web.Request) -> web.Response:
        body = await request.json()
        username = str(body.get("username", "")).strip()
        password = str(body.get("password", ""))
        async with async_session() as session:
            player = await PlayerRepo(session).authenticate(username, password)
        if player is None:
            return web.json_response(
                {"ok": False, "errors": ["Invalid username or password."]}, status=401
            )
        profile = await _resolve_staff_profile(server, player.id, player.username)
        if not profile.has("content_publish"):
            return web.json_response(
                {"ok": False, "errors": ["Your account can't publish content."]}, status=403
            )
        token = secrets.token_urlsafe(32)
        sessions[token] = _Session(
            player_id=player.id,
            username=player.username,
            expires_at=time.time() + SESSION_TTL_SECONDS,
        )
        resp = web.json_response({"ok": True, "username": player.username})
        resp.set_cookie(
            SESSION_COOKIE, token, httponly=True, samesite="Strict", max_age=SESSION_TTL_SECONDS
        )
        return resp

    async def logout(request: web.Request) -> web.Response:
        token = request.cookies.get(SESSION_COOKIE)
        if token is not None:
            sessions.pop(token, None)
        resp = web.json_response({"ok": True})
        resp.del_cookie(SESSION_COOKIE)
        return resp

    # -- weapons ----------------------------------------------------------

    def _weapon_doc(weapon_id: str) -> dict | None:
        config = server.content.weapons.get(weapon_id)
        if config is None:
            return None
        doc = dataclasses.asdict(config)
        # Not authored fields: weapon_id is the filename, silenced is
        # stamped at runtime by the Suppressor attachment (4.5).
        doc.pop("weapon_id", None)
        doc.pop("silenced", None)
        return doc

    async def list_weapons(_request: web.Request) -> web.Response:
        return web.json_response({"ids": sorted(server.content.weapons)})

    async def get_weapon(request: web.Request) -> web.Response:
        weapon_id = request.match_info["weapon_id"]
        doc = _weapon_doc(weapon_id)
        if doc is None:
            return web.json_response({"ok": False, "errors": ["No such weapon."]}, status=404)
        return web.json_response({"ok": True, "weapon_id": weapon_id, "doc": doc})

    async def preview_weapon(request: web.Request) -> web.Response:
        body = await request.json()
        doc = body.get("doc")
        if not isinstance(doc, dict):
            return web.json_response(
                {"ok": False, "errors": ["Missing weapon document."]}, status=400
            )
        return web.json_response({"ok": True, "report": test_fire_report(doc)})

    async def publish_weapon(request: web.Request) -> web.Response:
        weapon_id = request.match_info["weapon_id"]
        body = await request.json()
        doc = body.get("doc")
        if not ID_PATTERN.fullmatch(weapon_id):
            return web.json_response(
                {
                    "ok": False,
                    "errors": ["Weapon id must be lowercase letters, digits, underscores."],
                },
                status=400,
            )
        if not isinstance(doc, dict):
            return web.json_response(
                {"ok": False, "errors": ["Missing weapon document."]}, status=400
            )
        errors = validate_weapon_data(doc, weapon_id)
        if errors:
            return web.json_response({"ok": False, "errors": errors[:6]}, status=422)
        session: _Session = request[SESSION_KEY]
        reason = str(body.get("reason") or "-")
        if not await _audit(session.player_id, f"publish weapon {weapon_id}", reason):
            return web.json_response(
                {"ok": False, "errors": ["Staff system unavailable; not published."]}, status=503
            )
        target = server.content.content_dir / "weapons" / f"{weapon_id}.json"
        tmp = target.with_suffix(".json.new")
        tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(target)
        try:
            fresh = ContentRegistry.load(server.content.content_dir)
        except ContentError as exc:
            # The written file is valid per-weapon but the whole registry
            # load can still fail (e.g. a duplicate elsewhere) -- roll
            # the file back rather than leave a server that can't boot.
            target.unlink(missing_ok=True)
            return web.json_response(
                {"ok": False, "errors": [f"Registry reload failed, publish rolled back: {exc}"]},
                status=422,
            )
        server.content = fresh
        if server.content.weapons.get(server.default_weapon.weapon_id) is not None:
            server.default_weapon = server.content.weapons[server.default_weapon.weapon_id]
        return web.json_response({"ok": True, "weapon_id": weapon_id, "saved": str(target)})

    # -- vehicles -----------------------------------------------------

    def _vehicle_doc(vehicle_id: str) -> dict | None:
        config = server.content.vehicles.get(vehicle_id)
        if config is None:
            return None
        doc = dataclasses.asdict(config)
        doc.pop("vehicle_id", None)  # derived from the filename
        return doc

    async def list_vehicles(_request: web.Request) -> web.Response:
        return web.json_response({"ids": sorted(server.content.vehicles)})

    async def get_vehicle(request: web.Request) -> web.Response:
        vehicle_id = request.match_info["vehicle_id"]
        doc = _vehicle_doc(vehicle_id)
        if doc is None:
            return web.json_response({"ok": False, "errors": ["No such vehicle."]}, status=404)
        return web.json_response({"ok": True, "vehicle_id": vehicle_id, "doc": doc})

    async def preview_vehicle(request: web.Request) -> web.Response:
        body = await request.json()
        doc = body.get("doc")
        if not isinstance(doc, dict):
            return web.json_response(
                {"ok": False, "errors": ["Missing vehicle document."]}, status=400
            )
        mounted_doc = None
        weapon_id = doc.get("mounted_weapon_id")
        if isinstance(weapon_id, str):
            mounted_doc = _weapon_doc(weapon_id)
        return web.json_response({"ok": True, "report": test_drive_report(doc, mounted_doc)})

    async def publish_vehicle(request: web.Request) -> web.Response:
        vehicle_id = request.match_info["vehicle_id"]
        body = await request.json()
        doc = body.get("doc")
        if not ID_PATTERN.fullmatch(vehicle_id):
            return web.json_response(
                {
                    "ok": False,
                    "errors": ["Vehicle id must be lowercase letters, digits, underscores."],
                },
                status=400,
            )
        if not isinstance(doc, dict):
            return web.json_response(
                {"ok": False, "errors": ["Missing vehicle document."]}, status=400
            )
        errors = validate_vehicle_data(doc, vehicle_id, known_weapons=set(server.content.weapons))
        if errors:
            return web.json_response({"ok": False, "errors": errors[:6]}, status=422)
        session: _Session = request[SESSION_KEY]
        reason = str(body.get("reason") or "-")
        if not await _audit(session.player_id, f"publish vehicle {vehicle_id}", reason):
            return web.json_response(
                {"ok": False, "errors": ["Staff system unavailable; not published."]}, status=503
            )
        target = server.content.content_dir / "vehicles" / f"{vehicle_id}.json"
        tmp = target.with_suffix(".json.new")
        tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(target)
        try:
            fresh = ContentRegistry.load(server.content.content_dir)
        except ContentError as exc:
            target.unlink(missing_ok=True)
            return web.json_response(
                {"ok": False, "errors": [f"Registry reload failed, publish rolled back: {exc}"]},
                status=422,
            )
        server.content = fresh
        return web.json_response({"ok": True, "vehicle_id": vehicle_id, "saved": str(target)})

    app.router.add_get("/", index)
    app.router.add_post("/api/login", login)
    app.router.add_post("/api/logout", logout)
    app.router.add_get("/api/weapons", list_weapons)
    app.router.add_get("/api/weapons/{weapon_id}", get_weapon)
    app.router.add_post("/api/weapons/{weapon_id}", publish_weapon)
    app.router.add_post("/api/weapons/{weapon_id}/preview", preview_weapon)
    app.router.add_get("/api/vehicles", list_vehicles)
    app.router.add_get("/api/vehicles/{vehicle_id}", get_vehicle)
    app.router.add_post("/api/vehicles/{vehicle_id}", publish_vehicle)
    app.router.add_post("/api/vehicles/{vehicle_id}/preview", preview_vehicle)
    return app
