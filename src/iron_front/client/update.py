"""Client updater (Phase 6.1/6.2, README §8b): version check, package
download, verified apply, relaunch -- every step narrated over TTS, the
way ZHA's updater did (its downloader spoke whole-percent progress).

The trust model and the mechanics live in `common/release.py`; this
module is the client's narration and process plumbing around them:

- A failed update never blocks play: every failure narrates and the
  game starts anyway. An updater that can brick the client is worse
  than no updater.
- Disabled unless IRON_FRONT_UPDATE_URL is set -- a dev checkout has
  nothing to update against and shouldn't phone home.
- An update is not gated on a yes/no prompt (the donors asked): the
  manifest is signed, every replaced file gets a `.old` backup, and
  refusing signed updates automatically would just strand players on
  unpatched builds.
"""
from __future__ import annotations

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

PACKAGE_NAME = "update_package.zip"

# Re-exported for the publisher tool and tests -- the manifest/signature
# vocabulary is common, but this is the module humans import.
from iron_front.common.release import (  # noqa: F401 -- re-exports
    MANIFEST_NAME,
    SIGNATURE_NAME,
    ReleaseManifest,
    UpdateNetworkError,
    UpdateSecurityError,
    manifest_from_json,
    manifest_to_json,
    parse_version,
    sign_manifest,
    verify_manifest_signature,
)


@dataclass
class UpdateConfig:
    base_url: str = ""
    """Update host root; empty disables the updater (dev default -- a
    source checkout has nothing to update against)."""
    pubkey_hex: str = RELEASE_PUBKEY
    current_version: str = APP_VERSION
    relaunch: Callable[[], None] = field(default=relaunch_process)

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> UpdateConfig:
        env = os.environ if environ is None else environ
        return cls(
            base_url=env.get("IRON_FRONT_UPDATE_URL", "").strip(),
            pubkey_hex=env.get("IRON_FRONT_UPDATE_PUBKEY", RELEASE_PUBKEY).strip(),
            current_version=env.get("IRON_FRONT_APP_VERSION", APP_VERSION).strip(),
        )


def run_update_flow(
    config: UpdateConfig,
    narrate: Callable[[str], None],
    target_dir: Path | None = None,
) -> bool:
    """Check, download, verify, install, relaunch -- narrating each step.
    Returns True only when the flow got all the way to relaunch (the
    default relaunch exits the process); every failure path narrates and
    returns False so the game still starts."""
    if not config.base_url:
        return False
    if target_dir is None:
        target_dir = Path(sys.argv[0]).resolve().parent
    narrate("Checking for updates.")
    try:
        manifest = fetch_signed_manifest(config.base_url, pubkey_hex=config.pubkey_hex)
    except UpdateError as exc:
        narrate(f"Update check failed, starting anyway. {exc}")
        return False
    if not is_newer(manifest.version, config.current_version):
        narrate(f"You are up to date, version {config.current_version}.")
        return False
    changelog = f" Changes: {manifest.changelog}" if manifest.changelog else ""
    narrate(f"Update to version {manifest.version} available.{changelog} Downloading.")
    with tempfile.TemporaryDirectory(prefix="ironfront-update-") as tmp:
        package = Path(tmp) / PACKAGE_NAME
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
            narrate(f"The update failed and was not installed. {exc}")
            return False
        narrate("Signature and checksum verified. Installing.")
        try:
            installed = apply_update(package, target_dir)
        except (UpdateError, OSError) as exc:
            narrate(f"The update failed and was not installed. {exc}")
            return False
    narrate(f"Update installed, {len(installed)} files. Restarting.")
    config.relaunch()
    return True
