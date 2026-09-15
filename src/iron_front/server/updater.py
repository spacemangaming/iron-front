"""Server updater (Phase 6.3, README §8b). No donor -- the references'
servers were updated by hand.

Today's server is a single asyncio process, so the flow is: fetch the
signed manifest (same pinned key as the client), download + verify the
package, merge it over the install dir, announce to connected players,
and re-exec. The *rolling* per-zone-worker restart the plan names needs
the Phase 3 worker model -- when workers exist, each worker drains its
zones into a sibling and restarts one at a time; `drain_and_restart`
is the hook that will grow that loop, and until then it stops the
world for a announced moment.

Like the client flow, failures never take the server down: a bad
manifest, a dead host, or a checksum miss logs and keeps the current
build serving.
"""
from __future__ import annotations

import logging
import os
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from iron_front.common.release import (
    UpdateError,
    apply_update,
    download_package,
    fetch_signed_manifest,
    is_newer,
    relaunch_process,
    verify_package,
)
from iron_front.common.version import APP_VERSION, RELEASE_PUBKEY

log = logging.getLogger(__name__)

SERVER_PACKAGE_NAME = "server_update_package.zip"


@dataclass
class ServerUpdateConfig:
    base_url: str = ""
    """Update host root; empty disables the updater (the default -- a
    dev checkout or a manually-managed deployment)."""
    pubkey_hex: str = RELEASE_PUBKEY
    current_version: str = APP_VERSION
    relaunch: Callable[[], None] = field(default=relaunch_process)

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> ServerUpdateConfig:
        env = os.environ if environ is None else environ
        return cls(
            base_url=env.get("IRON_FRONT_SERVER_UPDATE_URL", "").strip(),
            pubkey_hex=env.get("IRON_FRONT_UPDATE_PUBKEY", RELEASE_PUBKEY).strip(),
            current_version=env.get("IRON_FRONT_APP_VERSION", APP_VERSION).strip(),
        )


def run_server_update_flow(
    config: ServerUpdateConfig,
    narrate: Callable[[str], None],
    target_dir: Path | None = None,
    before_restart: Callable[[str], None] | None = None,
) -> bool:
    """Check, download, verify, install, then hand to `relaunch`.
    `before_restart` receives the new version -- the server announces
    the restart to players and gives them a moment before the process
    re-execs. Returns True only when relaunch was reached."""
    if not config.base_url:
        return False
    if target_dir is None:
        target_dir = Path(sys.argv[0]).resolve().parent
    narrate("Checking for updates.")
    try:
        manifest = fetch_signed_manifest(config.base_url, pubkey_hex=config.pubkey_hex)
    except UpdateError as exc:
        narrate(f"Update check failed, keeping the current build. {exc}")
        return False
    if not is_newer(manifest.version, config.current_version):
        narrate(f"Server is up to date, version {config.current_version}.")
        return False
    changelog = f" Changes: {manifest.changelog}" if manifest.changelog else ""
    narrate(f"Server update {manifest.version} available.{changelog} Downloading.")
    with tempfile.TemporaryDirectory(prefix="ironfront-server-update-") as tmp:
        package = Path(tmp) / SERVER_PACKAGE_NAME
        try:
            download_package(
                manifest.url,
                package,
                manifest.size,
                on_percent=lambda percent: narrate(f"Downloading: {percent} percent."),
            )
            narrate("Download complete. Verifying.")
            verify_package(package, manifest)
        except UpdateError as exc:
            narrate(f"The server update failed and was not installed. {exc}")
            return False
        narrate("Signature and checksum verified. Installing.")
        try:
            installed = apply_update(package, target_dir)
        except (UpdateError, OSError) as exc:
            narrate(f"The server update failed and was not installed. {exc}")
            return False
    narrate(f"Server update installed, {len(installed)} files. Restarting.")
    if before_restart is not None:
        before_restart(manifest.version)
    config.relaunch()
    return True
