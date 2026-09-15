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

SOUND_MANIFEST_NAME = "soundmanifest.json"
SOUND_SIGNATURE_NAME = "soundmanifest.json.sig"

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

# -- sound archive (6.4) ---------------------------------------------------


class SoundPackUpdateConfig:
    """Where the sealed sound archive lives and who vouches for updates.
    Enabled only when all three of update host, pack path, and pack key
    are configured -- a dev checkout (no pack) or a keyless install
    just never checks."""

    def __init__(
        self,
        base_url: str = "",
        pubkey_hex: str = RELEASE_PUBKEY,
        pack_path: Path | None = None,
        key: str = "",
    ) -> None:
        self.base_url = base_url
        self.pubkey_hex = pubkey_hex
        self.pack_path = pack_path
        self.key = key

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> SoundPackUpdateConfig:
        env = os.environ if environ is None else environ
        pack_path = env.get("IRON_FRONT_SOUNDS_DAT", "").strip()
        return cls(
            base_url=env.get("IRON_FRONT_UPDATE_URL", "").strip(),
            pubkey_hex=env.get("IRON_FRONT_UPDATE_PUBKEY", RELEASE_PUBKEY).strip(),
            pack_path=Path(pack_path) if pack_path else None,
            key=env.get("IRON_FRONT_PACK_KEY", ""),
        )

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.pack_path and self.key)

    @property
    def stamp_path(self) -> Path | None:
        return self.pack_path.with_name(self.pack_path.name + ".version") if self.pack_path else None

    def local_version(self) -> str:
        if self.stamp_path is None:
            return "0"
        try:
            return self.stamp_path.read_text(encoding="ascii").strip() or "0"
        except OSError:
            return "0"  # no stamp = first sound-pack install

    def write_stamp(self, version: str) -> None:
        if self.stamp_path is not None:
            self.stamp_path.write_text(version + "\n", encoding="ascii")


def run_sound_pack_update_flow(
    config: SoundPackUpdateConfig,
    narrate: Callable[[str], None],
) -> bool:
    """The sndversion.txt scheme from the donor, reworked onto the same
    signed channel as the app update: fetch, verify signature, download,
    re-check checksum, then open the downloaded archive with the real
    SoundPack reader BEFORE swapping it in (the validator-run-
    automatically part -- a corrupt or wrong-key pack never replaces a
    working one), and only then os.replace() + stamp. The swap happens
    before the game opens the archive this session, so the new sounds
    need no second restart."""
    if not config.enabled:
        return False
    assert config.pack_path is not None
    narrate("Checking for sound archive updates.")
    try:
        manifest = fetch_signed_manifest(
            config.base_url,
            manifest_name=SOUND_MANIFEST_NAME,
            signature_name=SOUND_SIGNATURE_NAME,
            pubkey_hex=config.pubkey_hex,
        )
    except UpdateError as exc:
        narrate(f"Sound archive check failed, keeping the current sounds. {exc}")
        return False
    current = config.local_version()
    if not is_newer(manifest.version, current):
        narrate(f"Sound archive is up to date, version {current}.")
        return False
    narrate(f"Sound archive update to version {manifest.version} available. Downloading.")
    incoming = config.pack_path.with_name(config.pack_path.name + ".new")
    try:
        download_package(
            manifest.url,
            incoming,
            manifest.size,
            on_percent=lambda percent: narrate(f"Downloading: {percent} percent."),
        )
        verify_package(incoming, manifest)
        narrate("Download complete. Validating the new archive.")
        from iron_front.common.soundpack import SoundPack, SoundPackError

        try:
            with SoundPack(incoming, config.key) as pack:
                count = len(pack)
        except SoundPackError as exc:
            raise UpdateError(f"the new sound archive is unusable: {exc}") from exc
        if count == 0:
            raise UpdateError("the new sound archive is empty")
    except UpdateError as exc:
        narrate(f"The sound archive update failed and was not installed. {exc}")
        incoming.unlink(missing_ok=True)
        return False
    incoming.replace(config.pack_path)
    config.write_stamp(manifest.version)
    narrate(f"Sound archive updated to version {manifest.version}, {count} sounds.")
    return True
