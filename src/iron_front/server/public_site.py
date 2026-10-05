"""Public Iron Front website and read-only live server-status API."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from aiohttp import web

from iron_front.common.paths import DEFAULT_WEBSITE_DIR
from iron_front.common.release import ReleaseManifest, fetch_signed_manifest
from iron_front.common.version import APP_VERSION

log = logging.getLogger("iron_front.server.public_site")

DEFAULT_DESCRIPTION = (
    "Iron Front is a persistent, multiplayer, audio-first tactical combat simulator "
    "built from the ground up for blind, low-vision, and sighted players."
)
RELEASE_CACHE_SECONDS = 60.0


class LobbyStatus(Protocol):
    def map_catalog(self) -> Mapping[str, Mapping[str, object]]: ...


ReleaseProvider = Callable[[], Awaitable[dict[str, object] | None]]


class ReleaseInfoCache:
    """Resolve the signed updater manifest without blocking aiohttp's loop."""

    def __init__(self) -> None:
        self._value: dict[str, object] | None = None
        self._checked_at = 0.0

    async def get(self) -> dict[str, object] | None:
        now = time.monotonic()
        if now - self._checked_at < RELEASE_CACHE_SECONDS:
            return self._value
        self._checked_at = now
        update_url = os.environ.get("IRON_FRONT_UPDATE_URL", "").strip()
        if update_url:
            try:
                manifest = await asyncio.to_thread(fetch_signed_manifest, update_url)
                self._value = _manifest_payload(manifest)
                return self._value
            except Exception:  # status must survive a dead update host
                log.warning("could not refresh public release manifest", exc_info=True)
                if self._value is not None:
                    return self._value
        direct_url = os.environ.get("IRON_FRONT_DOWNLOAD_URL", "").strip()
        if direct_url:
            self._value = {
                "version": os.environ.get("IRON_FRONT_DOWNLOAD_VERSION", APP_VERSION).strip(),
                "url": direct_url,
                "changelog": os.environ.get("IRON_FRONT_DOWNLOAD_CHANGELOG", "").strip(),
            }
        return self._value


def _manifest_payload(manifest: ReleaseManifest) -> dict[str, object]:
    return {
        "version": manifest.version,
        "url": manifest.url,
        "changelog": manifest.changelog,
        "size": manifest.size,
    }


def create_public_site_app(
    lobby: LobbyStatus,
    *,
    site_dir: Path = DEFAULT_WEBSITE_DIR,
    release_provider: ReleaseProvider | None = None,
) -> web.Application:
    """Serve static assets and live, read-only JSON from one origin."""
    site_dir = Path(site_dir)
    release_provider = release_provider or ReleaseInfoCache().get
    app = web.Application()

    @web.middleware
    async def security_headers(request: web.Request, handler):
        response = await handler(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; "
            "script-src 'self'; connect-src 'self'"
        )
        return response

    app.middlewares.append(security_headers)

    async def index(_request: web.Request) -> web.StreamResponse:
        return web.FileResponse(site_dir / "index.html")

    async def field_manual(_request: web.Request) -> web.StreamResponse:
        return web.FileResponse(site_dir / "readme.html")

    async def top_level_asset(request: web.Request) -> web.StreamResponse:
        return web.FileResponse(site_dir / request.match_info["filename"])

    async def status(_request: web.Request) -> web.Response:
        catalog = [dict(entry) for _, entry in sorted(lobby.map_catalog().items())]
        return web.json_response(
            {
                "ok": True,
                "motd": os.environ.get(
                    "IRON_FRONT_MOTD", "Welcome to Iron Front. Pick a front and deploy."
                ).strip(),
                "description": os.environ.get(
                    "IRON_FRONT_GAME_DESCRIPTION", DEFAULT_DESCRIPTION
                ).strip(),
                "online_players": sum(int(entry.get("player_count", 0)) for entry in catalog),
                "maps": catalog,
                "download": await release_provider(),
                "updated_at": datetime.now(UTC).isoformat(),
            },
            headers={"Cache-Control": "no-store"},
        )

    app.router.add_get("/", index)
    app.router.add_get("/readme.html", field_manual)
    app.router.add_get("/api/status", status)
    app.router.add_static("/assets/", site_dir / "assets", show_index=False)
    app.router.add_get("/{filename:styles\\.css|app\\.js}", top_level_asset)
    return app


async def start_public_site(
    lobby: LobbyStatus,
    host: str,
    port: int,
    *,
    site_dir: Path = DEFAULT_WEBSITE_DIR,
) -> web.AppRunner:
    app = create_public_site_app(lobby, site_dir=site_dir)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    log.info("public website listening on http://%s:%d", host, port)
    return runner
