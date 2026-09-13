"""Client updater (Phase 6.1/6.2, README §8b): version check, package
download, verified apply, relaunch -- every step narrated over TTS, the
way ZHA's updater did (its downloader spoke whole-percent progress), but
with the trust model the donors never had:

- ZHA compared `version.txt` strings and unzipped whatever it downloaded;
  City of Division outright disabled SSL verification. Here the manifest
  is Ed25519-signed (6.2) and the client pins the verify key, so a
  compromised update host still can't ship code. The package checksum in
  the signed manifest is re-checked after download.
- Packages are partial by default: whatever the publisher zipped is
  merged over the install, with each replaced file backed up to
  `<name>.old` (ZHA's unzip did this so a locked exe/DLL on Windows
  wouldn't abort mid-update) -- one backup generation, newest wins.
- A failed update never blocks play: every failure narrates and the
  game starts anyway. An updater that can brick the client is worse
  than no updater.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from nacl.exceptions import BadSignatureError
from nacl.signing import SigningKey, VerifyKey

from iron_front.common.version import APP_VERSION, RELEASE_PUBKEY

MANIFEST_NAME = "manifest.json"
SIGNATURE_NAME = "manifest.json.sig"
PACKAGE_NAME = "update_package.zip"

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_DRIVE_PATH = re.compile(r"^[A-Za-z]:")


class UpdateError(Exception):
    """Base for update failures -- always narrated, never fatal."""


class UpdateNetworkError(UpdateError):
    """The update host was unreachable, or a download broke mid-flight."""


class UpdateSecurityError(UpdateError):
    """The manifest's signature didn't verify, or a package entry tried
    to escape the install directory. Refuses the update outright."""


# -- manifest (6.2) --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReleaseManifest:
    version: str
    url: str
    sha256: str
    size: int
    changelog: str


def manifest_from_json(data: bytes) -> ReleaseManifest:
    """Parse the signed manifest bytes. Strict on purpose: a manifest is
    trusted input to an installer, so wrong-typed or missing fields are
    a refused update, not a best-effort guess."""
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateError(f"manifest is not valid JSON: {exc}") from exc
    if not isinstance(doc, dict):
        raise UpdateError("manifest must be a JSON object")
    missing = [key for key in ("version", "url", "sha256", "size", "changelog") if key not in doc]
    if missing:
        raise UpdateError(f"manifest is missing: {', '.join(missing)}")
    version, url, sha256, size, changelog = (
        doc["version"],
        doc["url"],
        doc["sha256"],
        doc["size"],
        doc["changelog"],
    )
    if not isinstance(version, str) or not version.strip():
        raise UpdateError("manifest 'version' must be a non-empty string")
    if not isinstance(url, str) or not url.strip():
        raise UpdateError("manifest 'url' must be a non-empty string")
    if not isinstance(sha256, str) or not _HEX64.match(sha256):
        raise UpdateError("manifest 'sha256' must be 64 hex characters")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise UpdateError("manifest 'size' must be a positive int")
    if not isinstance(changelog, str):
        raise UpdateError("manifest 'changelog' must be a string")
    return ReleaseManifest(
        version=version.strip(),
        url=url.strip(),
        sha256=sha256,
        size=size,
        changelog=changelog.strip(),
    )


def manifest_to_json(manifest: ReleaseManifest) -> bytes:
    """The publisher's byte-exact encoding -- the signed bytes and the
    served bytes must be identical, so both sides go through this."""
    doc = {
        "version": manifest.version,
        "url": manifest.url,
        "sha256": manifest.sha256,
        "size": manifest.size,
        "changelog": manifest.changelog,
    }
    return json.dumps(doc, sort_keys=True).encode("utf-8")


def parse_version(text: str) -> tuple[int, ...]:
    parts = text.strip().split(".")
    for part in parts:
        if not part.isdigit():
            raise UpdateError(f"version '{text}' is not dot-separated integers")
    return tuple(int(part) for part in parts)


def is_newer(candidate: str, current: str) -> bool:
    """True when candidate > current. Components pad with zeros, so
    "1.2" vs "1.2.0" is equal, and "1.10" beats "1.9" numerically (a
    plain string compare -- the donors' version.txt -- says otherwise)."""
    left, right = parse_version(candidate), parse_version(current)
    width = max(len(left), len(right))
    left += (0,) * (width - len(left))
    right += (0,) * (width - len(right))
    return left > right


def sign_manifest(data: bytes, seed_hex: str) -> str:
    """Publisher side: the Ed25519 signature (hex) over the exact
    manifest bytes that get served."""
    return SigningKey(bytes.fromhex(seed_hex)).sign(data).signature.hex()


def verify_manifest_signature(data: bytes, signature_hex: str, pubkey_hex: str) -> None:
    try:
        signature = bytes.fromhex(signature_hex)
    except ValueError as exc:
        raise UpdateSecurityError("release signature is not hex") from exc
    try:
        VerifyKey(bytes.fromhex(pubkey_hex)).verify(data, signature)
    except (BadSignatureError, ValueError) as exc:
        raise UpdateSecurityError("release signature check failed") from exc


# -- transfer --------------------------------------------------------------


def _http_get(url: str, timeout: float = 10.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": f"IronFront/{APP_VERSION}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def fetch_manifest(base_url: str, pubkey_hex: str = RELEASE_PUBKEY) -> ReleaseManifest:
    """GET manifest.json + .sig from the update host and verify the
    signature against the pinned key *before* parsing the manifest."""
    base = base_url.rstrip("/")
    try:
        data = _http_get(f"{base}/{MANIFEST_NAME}")
        signature = _http_get(f"{base}/{SIGNATURE_NAME}")
    except (OSError, urllib.error.URLError) as exc:
        raise UpdateNetworkError(f"could not reach the update host: {exc}") from exc
    try:
        signature_hex = signature.decode("ascii").strip()
    except UnicodeDecodeError as exc:
        raise UpdateSecurityError("release signature is not ASCII hex") from exc
    verify_manifest_signature(data, signature_hex, pubkey_hex)
    return manifest_from_json(data)


def download_package(
    url: str,
    dest: Path,
    size: int,
    on_percent: Callable[[int], None] | None = None,
    timeout: float = 30.0,
) -> Path:
    """Stream the package to `dest`, reporting each crossed whole
    percent -- the donor spoke progress and this client narrates it, but
    at 10% steps: a percent-spoken 200 MB sound pack is a TTS flood."""
    request = urllib.request.Request(url, headers={"User-Agent": f"IronFront/{APP_VERSION}"})
    downloaded = 0
    last_reported = -1
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, open(dest, "wb") as out:
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                percent = min(downloaded * 100 // size, 100)
                if on_percent is not None and percent // 10 > last_reported // 10:
                    last_reported = percent
                    on_percent(percent)
    except (OSError, urllib.error.URLError) as exc:
        dest.unlink(missing_ok=True)
        raise UpdateNetworkError(f"download failed: {exc}") from exc
    if downloaded != size:
        dest.unlink(missing_ok=True)
        raise UpdateNetworkError(f"download truncated: {downloaded} of {size} bytes")
    return dest


def verify_package(package: Path, manifest: ReleaseManifest) -> None:
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    if digest != manifest.sha256:
        raise UpdateSecurityError("package checksum does not match the signed manifest")


# -- apply (ZHA unzip's backup scheme, plus the safety it lacked) ----------


def _member_target(name: str, target_dir: Path) -> Path:
    """Resolve an archive member against the install dir, refusing
    anything that escapes it (zip-slip: an archive entry named
    `../../startup` or `C:\\evil` must never write outside the game)."""
    if name.startswith(("/", "\\")) or _DRIVE_PATH.match(name):
        raise UpdateSecurityError(f"unsafe path in package: {name}")
    parts = Path(name).parts
    if ".." in parts:
        raise UpdateSecurityError(f"unsafe path in package: {name}")
    target = (target_dir / Path(*parts)).resolve()
    if not target.is_relative_to(target_dir.resolve()):
        raise UpdateSecurityError(f"unsafe path in package: {name}")
    return target


def apply_update(package: Path, target_dir: Path) -> list[str]:
    """Merge the package over the install dir. Every replaced file goes
    to `<name>.old` first (rotated -- one generation), so a crash
    mid-update or a locked file costs at most one manual restore."""
    installed: list[str] = []
    with zipfile.ZipFile(package) as archive:
        for member in archive.infolist():
            if member.is_dir():
                continue
            target = _member_target(member.filename, target_dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                backup = target.with_name(target.name + ".old")
                backup.unlink(missing_ok=True)
                target.rename(backup)
            with archive.open(member) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            installed.append(member.filename)
    return installed


# -- the flow (6.1) --------------------------------------------------------


def _default_relaunch() -> None:
    """Re-exec the same command line. The sleep lets the TTS backend
    flush 'Restarting' before the process dies; os._exit skips the
    interpreter teardown that could otherwise tear down FMOD/wx loudly."""
    subprocess.Popen([sys.executable, *sys.argv])
    time.sleep(1.5)
    os._exit(0)


@dataclass
class UpdateConfig:
    base_url: str = ""
    """Update host root; empty disables the updater (dev default -- a
    source checkout has nothing to update against)."""
    pubkey_hex: str = RELEASE_PUBKEY
    current_version: str = APP_VERSION
    relaunch: Callable[[], None] = field(default=_default_relaunch)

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
        manifest = fetch_manifest(config.base_url, config.pubkey_hex)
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
