from __future__ import annotations

from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from iron_front.server.public_site import ReleaseInfoCache, create_public_site_app

WEBSITE_DIR = Path(__file__).resolve().parents[2] / "website"


class FakeLobby:
    def map_catalog(self) -> dict[str, dict[str, object]]:
        return {
            "river_crossing": {
                "id": "river_crossing",
                "name": "River Crossing",
                "description": "Cross the defended river.",
                "style": "Combined arms",
                "width": 320,
                "height": 240,
                "player_count": 3,
                "domains": ["land", "water", "air"],
            },
            "old_quarter": {
                "id": "old_quarter",
                "name": "Old Quarter",
                "description": "Fight through the central market.",
                "style": "Urban infantry",
                "width": 180,
                "height": 180,
                "player_count": 2,
                "domains": ["land"],
            },
        }


@pytest.mark.asyncio
async def test_status_reports_live_lobby_and_release(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IRON_FRONT_MOTD", "Hold the eastern bank.")
    monkeypatch.setenv("IRON_FRONT_GAME_DESCRIPTION", "An audio-first war game.")

    async def release() -> dict[str, object]:
        return {
            "version": "1.2.3",
            "url": "https://downloads.example/iron-front.zip",
            "changelog": "New fronts online.",
        }

    app = create_public_site_app(
        FakeLobby(), site_dir=WEBSITE_DIR, release_provider=release
    )
    async with TestClient(TestServer(app)) as client:
        response = await client.get("/api/status")
        payload = await response.json()

    assert response.status == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert payload["motd"] == "Hold the eastern bank."
    assert payload["description"] == "An audio-first war game."
    assert payload["online_players"] == 5
    assert [entry["id"] for entry in payload["maps"]] == [
        "old_quarter",
        "river_crossing",
    ]
    assert payload["download"]["version"] == "1.2.3"
    assert payload["updated_at"].endswith("+00:00")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/", "Hear the"),
        ("/readme.html", "Field Manual"),
        ("/styles.css", "Field manual"),
        ("/app.js", "refreshStatus"),
    ],
)
async def test_public_site_serves_pages_and_assets(path: str, expected: str) -> None:
    async def no_release() -> None:
        return None

    app = create_public_site_app(
        FakeLobby(), site_dir=WEBSITE_DIR, release_provider=no_release
    )
    async with TestClient(TestServer(app)) as client:
        response = await client.get(path)
        body = await response.text()

    assert response.status == 200
    assert expected in body


@pytest.mark.asyncio
async def test_public_site_serves_brand_logo() -> None:
    async def no_release() -> None:
        return None

    app = create_public_site_app(
        FakeLobby(), site_dir=WEBSITE_DIR, release_provider=no_release
    )
    async with TestClient(TestServer(app)) as client:
        response = await client.get("/assets/iron-front-logo.png")
        body = await response.read()

    assert response.status == 200
    assert response.content_type == "image/png"
    assert body.startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_release_cache_uses_direct_download_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("IRON_FRONT_UPDATE_URL", raising=False)
    monkeypatch.setenv("IRON_FRONT_DOWNLOAD_URL", "https://downloads.example/latest.zip")
    monkeypatch.setenv("IRON_FRONT_DOWNLOAD_VERSION", "2.0.0")
    monkeypatch.setenv("IRON_FRONT_DOWNLOAD_CHANGELOG", "Public release.")

    assert await ReleaseInfoCache().get() == {
        "version": "2.0.0",
        "url": "https://downloads.example/latest.zip",
        "changelog": "Public release.",
    }
