"""FTP publishing pipeline for game updates and soundpacks (web admin panel).

Takes an update archive (client package, soundpack, or server build),
computes SHA-256 and size, generates and Ed25519-signs the release manifest
against IRON_FRONT_UPDATE_SEED, uploads all assets to the configured remote
FTP server, and returns the publication manifest.
"""
from __future__ import annotations

import dataclasses
import ftplib
import hashlib
import io
import logging
import os
import re
from dataclasses import dataclass
from typing import Any

from iron_front.common.release import (
    ReleaseManifest,
    manifest_to_json,
    sign_manifest,
)

log = logging.getLogger(__name__)

_HEX64 = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)


@dataclass
class FtpConfig:
    host: str = ""
    port: int = 21
    user: str = "anonymous"
    password: str = ""
    remote_dir: str = "/"
    use_tls: bool = False
    timeout: float = 30.0

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> FtpConfig:
        if environ is None:
            from iron_front.server.config import load_server_config

            cfg = load_server_config()
            return cls(
                host=cfg.ftp_host,
                port=cfg.ftp_port,
                user=cfg.ftp_user,
                password=cfg.ftp_password,
                remote_dir=cfg.ftp_dir,
                use_tls=cfg.ftp_tls,
            )
        return cls(
            host=environ.get("IRON_FRONT_FTP_HOST", "").strip(),
            port=int(environ.get("IRON_FRONT_FTP_PORT", "21").strip() or 21),
            user=environ.get("IRON_FRONT_FTP_USER", "anonymous").strip() or "anonymous",
            password=environ.get("IRON_FRONT_FTP_PASS", "").strip(),
            remote_dir=environ.get("IRON_FRONT_FTP_DIR", "/").strip() or "/",
            use_tls=environ.get("IRON_FRONT_FTP_TLS", "").strip().lower() in ("1", "true", "yes"),
        )


def _ensure_remote_dir(ftp: ftplib.FTP, remote_dir: str) -> None:
    """Recursively creates and navigates to the specified remote directory."""
    clean_dir = remote_dir.replace("\\", "/").strip("/")
    if not clean_dir:
        return
    if remote_dir.startswith("/"):
        ftp.cwd("/")
    for part in clean_dir.split("/"):
        if not part:
            continue
        try:
            ftp.cwd(part)
        except ftplib.error_perm:
            try:
                ftp.mkd(part)
            except ftplib.error_perm:
                pass  # May already exist or permissions error
            ftp.cwd(part)


def upload_files_to_ftp(
    files: dict[str, bytes],
    config: FtpConfig,
) -> list[str]:
    """Uploads a dictionary of {remote_filename: data_bytes} to the FTP server.

    Connects, optionally negotiates TLS, sets binary mode, navigates to the
    destination folder (creating missing segments), stores all files, and quits.
    Returns the list of uploaded filenames.
    """
    if not config.host:
        raise ValueError("FTP host is not configured.")

    ftp_cls = ftplib.FTP_TLS if config.use_tls else ftplib.FTP
    ftp = ftp_cls(timeout=config.timeout)
    uploaded: list[str] = []
    try:
        log.info("ftp connecting to %s:%d (tls=%s)", config.host, config.port, config.use_tls)
        ftp.connect(config.host, config.port)
        ftp.login(config.user, config.password)
        if config.use_tls and isinstance(ftp, ftplib.FTP_TLS):
            ftp.prot_p()

        if config.remote_dir and config.remote_dir != "/":
            _ensure_remote_dir(ftp, config.remote_dir)

        for filename, data in files.items():
            bio = io.BytesIO(data)
            ftp.storbinary(f"STOR {filename}", bio)
            uploaded.append(filename)
            log.info("ftp upload: stored %s (%d bytes)", filename, len(data))

        ftp.quit()
        return uploaded
    except Exception:
        try:
            ftp.close()
        except OSError:
            log.warning("failed to cleanly close FTP connection", exc_info=True)
        raise


def package_and_publish_update(
    file_bytes: bytes,
    filename: str,
    version: str,
    update_type: str = "client",
    changelog: str = "",
    package_url: str = "",
    base_url: str = "",
    seed_hex: str = "",
    ftp_config: FtpConfig | None = None,
) -> dict[str, Any]:
    """Prepares manifest and signature, then uploads package and metadata via FTP."""
    if not file_bytes:
        raise ValueError("Cannot publish an empty update package.")
    version = version.strip()
    if not version:
        raise ValueError("Version string cannot be empty.")

    update_type = update_type.strip().lower()
    if update_type not in ("client", "soundpack", "server"):
        raise ValueError(f"Unknown update type '{update_type}'. Must be client, soundpack, or server.")

    # Determine remote filenames and manifest naming conventions
    if update_type == "soundpack":
        remote_filename = f"sounds-{version}.dat"
        manifest_name = "soundmanifest.json"
        sig_name = "soundmanifest.json.sig"
    elif update_type == "server":
        remote_filename = f"server-{version}.zip"
        manifest_name = "manifest.json"
        sig_name = "manifest.json.sig"
    else:  # client
        remote_filename = f"if-{version}.zip"
        manifest_name = "manifest.json"
        sig_name = "manifest.json.sig"

    # Derive public download URL if needed
    final_url = package_url.strip()
    if not final_url:
        clean_base = (base_url or os.environ.get("IRON_FRONT_UPDATE_URL", "")).rstrip("/")
        if clean_base:
            final_url = f"{clean_base}/{remote_filename}"
        else:
            final_url = f"/{remote_filename}"

    # Signing seed
    effective_seed = (seed_hex or os.environ.get("IRON_FRONT_UPDATE_SEED", "")).strip()
    if not effective_seed:
        raise ValueError("IRON_FRONT_UPDATE_SEED (64 hex characters) is required to sign the update manifest.")
    if not _HEX64.fullmatch(effective_seed):
        raise ValueError("Signing seed must be 64 hex characters (32 bytes).")

    # Generate release manifest
    manifest = ReleaseManifest(
        version=version,
        url=final_url,
        sha256=hashlib.sha256(file_bytes).hexdigest(),
        size=len(file_bytes),
        changelog=changelog.strip(),
    )
    manifest_bytes = manifest_to_json(manifest)
    signature = sign_manifest(manifest_bytes, effective_seed)

    files_to_upload = {
        remote_filename: file_bytes,
        manifest_name: manifest_bytes,
        sig_name: (signature + "\n").encode("ascii"),
    }

    config = ftp_config or FtpConfig.from_env()
    uploaded = upload_files_to_ftp(files_to_upload, config)

    return {
        "ok": True,
        "version": version,
        "update_type": update_type,
        "remote_filename": remote_filename,
        "manifest_name": manifest_name,
        "sig_name": sig_name,
        "uploaded_files": uploaded,
        "manifest": dataclasses.asdict(manifest),
        "package_url": final_url,
    }
