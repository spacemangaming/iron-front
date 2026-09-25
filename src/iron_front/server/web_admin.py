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

import asyncio
import dataclasses
import json
import logging
import os
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from aiohttp import web

from iron_front.common.data_editor import test_drive_report, test_fire_report
from iron_front.server.config import (
    ServerConfig,
    generate_new_signing_seed,
    load_server_config,
    save_server_config,
)
from iron_front.server.content.loader import (
    ContentError,
    ContentRegistry,
    validate_vehicle_data,
    validate_weapon_data,
)
from iron_front.server.db.repo.players import PlayerRepo
from iron_front.server.db.repo.staff import StaffRepo
from iron_front.server.db.session import async_session
from iron_front.server.ftp_publisher import FtpConfig, package_and_publish_update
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
    admin server in). Also checks owner_usernames in server_config.json."""
    from iron_front.server.main import OWNER_USERNAMES

    cfg = load_server_config()
    all_owners = OWNER_USERNAMES | set(cfg.owner_usernames)

    profile = StaffProfile(player_id=str(player_id))
    roles = server.content.roles
    if username in all_owners and "owner" in roles.roles:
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

    # -- updates & publishing -----------------------------------------

    async def get_update_config(_request: web.Request) -> web.Response:
        return web.json_response({
            "ok": True,
            "update_url": os.environ.get("IRON_FRONT_UPDATE_URL", ""),
            "ftp_host": os.environ.get("IRON_FRONT_FTP_HOST", ""),
            "ftp_port": int(os.environ.get("IRON_FRONT_FTP_PORT", "21") or 21),
            "ftp_user": os.environ.get("IRON_FRONT_FTP_USER", "anonymous"),
            "ftp_dir": os.environ.get("IRON_FRONT_FTP_DIR", "/"),
            "ftp_tls": os.environ.get("IRON_FRONT_FTP_TLS", "").strip().lower() in ("1", "true", "yes"),
            "has_seed": bool(os.environ.get("IRON_FRONT_UPDATE_SEED", "").strip()),
            "has_ftp_pass": bool(os.environ.get("IRON_FRONT_FTP_PASS", "").strip()),
        })

    async def publish_update(request: web.Request) -> web.Response:
        session: _Session = request[SESSION_KEY]
        profile = await _resolve_staff_profile(server, session.player_id, session.username)
        if not (profile.has("content_publish") or profile.has("server_update")):
            return web.json_response(
                {"ok": False, "errors": ["You do not have permission to publish updates."]},
                status=403,
            )

        post = await request.post()
        file_field = post.get("file")
        if file_field is None:
            return web.json_response({"ok": False, "errors": ["No update file uploaded."]}, status=400)

        filename = "update.zip"
        if hasattr(file_field, "filename") and file_field.filename:
            filename = file_field.filename
        if hasattr(file_field, "file"):
            file_bytes = file_field.file.read()
        elif isinstance(file_field, (bytes, bytearray)):
            file_bytes = bytes(file_field)
        else:
            return web.json_response({"ok": False, "errors": ["Invalid file payload."]}, status=400)

        if not file_bytes:
            return web.json_response({"ok": False, "errors": ["Uploaded file is empty."]}, status=400)

        version = str(post.get("version", "")).strip()
        if not version:
            return web.json_response({"ok": False, "errors": ["Target version is required."]}, status=400)

        update_type = str(post.get("update_type", "client")).strip().lower()
        changelog = str(post.get("changelog", "")).strip()
        package_url = str(post.get("package_url", "")).strip()
        base_url = str(post.get("base_url", "")).strip()
        seed_hex = str(post.get("seed_hex", "")).strip()
        reason = str(post.get("reason", "")).strip() or f"publish {update_type} update {version}"

        restart_clients = str(post.get("restart_clients", "true")).lower() in ("1", "true", "yes", "on")
        restart_server = str(post.get("restart_server", "false")).lower() in ("1", "true", "yes", "on")

        ftp_host = str(post.get("ftp_host", "")).strip() or os.environ.get("IRON_FRONT_FTP_HOST", "").strip()
        if not ftp_host:
            return web.json_response({"ok": False, "errors": ["FTP host is required."]}, status=400)

        ftp_port = int(str(post.get("ftp_port", "")).strip() or os.environ.get("IRON_FRONT_FTP_PORT", "21") or 21)
        ftp_user = str(post.get("ftp_user", "")).strip() or os.environ.get("IRON_FRONT_FTP_USER", "anonymous").strip() or "anonymous"
        ftp_pass = str(post.get("ftp_password", "")).strip() or os.environ.get("IRON_FRONT_FTP_PASS", "").strip()
        ftp_dir = str(post.get("ftp_dir", "")).strip() or os.environ.get("IRON_FRONT_FTP_DIR", "/").strip() or "/"
        ftp_tls = str(post.get("ftp_tls", "")).lower() in ("1", "true", "yes", "on") or os.environ.get("IRON_FRONT_FTP_TLS", "").lower() in ("1", "true", "yes")

        ftp_config = FtpConfig(
            host=ftp_host,
            port=ftp_port,
            user=ftp_user,
            password=ftp_pass,
            remote_dir=ftp_dir,
            use_tls=ftp_tls,
        )

        if not await _audit(session.player_id, f"publish update {version} ({update_type})", reason):
            return web.json_response(
                {"ok": False, "errors": ["Staff audit failed; publish refused."]}, status=503
            )

        try:
            result = await asyncio.to_thread(
                package_and_publish_update,
                file_bytes=file_bytes,
                filename=filename,
                version=version,
                update_type=update_type,
                changelog=changelog,
                package_url=package_url,
                base_url=base_url,
                seed_hex=seed_hex,
                ftp_config=ftp_config,
            )
        except Exception as exc:
            log.exception("ftp update publish failed")
            return web.json_response(
                {"ok": False, "errors": [f"Update publish failed: {exc}"]}, status=400
            )

        # Broadcast restart announcement packet to all connected clients so they trigger updaters
        if restart_clients:
            await server.broadcast_restart(
                version=version,
                update_url=result.get("package_url", ""),
                restart_client=True,
            )

        # Schedule server process restart if requested
        if restart_server:
            server.schedule_restart(delay=2.0)

        return web.json_response({"ok": True, "result": result})

    # -- settings management ------------------------------------------

    async def get_settings(_request: web.Request) -> web.Response:
        cfg = load_server_config()
        return web.json_response({"ok": True, "settings": cfg.to_dict(redact_secrets=False)})

    async def save_settings(request: web.Request) -> web.Response:
        session: _Session = request[SESSION_KEY]
        profile = await _resolve_staff_profile(server, session.player_id, session.username)
        if not (profile.has("roles_manage") or profile.has("content_publish") or profile.level >= 100):
            return web.json_response(
                {"ok": False, "errors": ["You do not have permission to manage server settings."]},
                status=403,
            )

        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "errors": ["Invalid settings body."]}, status=400)

        current = load_server_config()
        data = dict(body)

        # Preserve secret values if left blank or masked in UI
        if data.get("ftp_password") in ("", "******") and current.ftp_password:
            data["ftp_password"] = current.ftp_password
        if not data.get("update_seed") or str(data.get("update_seed", "")).startswith("***"):
            data["update_seed"] = current.update_seed

        new_cfg = ServerConfig.from_dict(data)

        reason = str(body.get("reason", "")).strip() or "modify server settings"
        if not await _audit(session.player_id, "modify server settings", reason):
            return web.json_response(
                {"ok": False, "errors": ["Staff audit failed; settings not saved."]}, status=503
            )

        save_server_config(new_cfg)
        return web.json_response({"ok": True, "saved": True, "settings": new_cfg.to_dict(redact_secrets=False)})

    async def api_generate_seed(_request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "seed": generate_new_signing_seed()})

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
    app.router.add_get("/api/updates/config", get_update_config)
    app.router.add_post("/api/updates/publish", publish_update)
    app.router.add_get("/api/settings", get_settings)
    app.router.add_post("/api/settings", save_settings)
    app.router.add_post("/api/settings/generate-seed", api_generate_seed)
    return app
