"""Persistent server configuration for Iron Front (Plan §8, web admin settings).

Allows operators to configure and persist FTP deployment parameters,
update URLs, cryptographic signing seeds, and owner usernames directly
from the web admin panel without modifying environment files.

Settings in server_config.json take precedence over system environment
variables, with environment variables acting as initial fallbacks.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nacl.signing import SigningKey

log = logging.getLogger(__name__)

def _default_config_path() -> Path:
    if os.name == "nt":
        root = Path(os.environ.get("PROGRAMDATA", Path.home() / "AppData" / "Local"))
        return root / "SpacemanProductions" / "IronFront" / "server_config.json"
    root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return root / "iron-front" / "server_config.json"


DEFAULT_CONFIG_PATH = _default_config_path()
_HEX64 = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)


@dataclass
class ServerConfig:
    # Update & distribution
    update_url: str = ""
    update_seed: str = ""

    # FTP publishing defaults
    ftp_host: str = ""
    ftp_port: int = 21
    ftp_user: str = "anonymous"
    ftp_password: str = ""
    ftp_dir: str = "/"
    ftp_tls: bool = False

    # Staff & access control
    owner_usernames: list[str] = field(default_factory=list)

    # Simulation defaults
    default_map: str = "proving_ground"
    default_weapon: str = "grenner_p9"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ServerConfig:
        owners = data.get("owner_usernames", [])
        if isinstance(owners, str):
            owners = [u.strip() for u in owners.split(",") if u.strip()]
        elif not isinstance(owners, list):
            owners = []

        return cls(
            update_url=str(data.get("update_url", "")).strip(),
            update_seed=str(data.get("update_seed", "")).strip(),
            ftp_host=str(data.get("ftp_host", "")).strip(),
            ftp_port=int(data.get("ftp_port", 21) or 21),
            ftp_user=str(data.get("ftp_user", "anonymous") or "anonymous").strip(),
            ftp_password=str(data.get("ftp_password", "")).strip(),
            ftp_dir=str(data.get("ftp_dir", "/") or "/").strip(),
            ftp_tls=bool(data.get("ftp_tls", False)),
            owner_usernames=[str(u).strip() for u in owners if str(u).strip()],
            default_map=str(data.get("default_map", "proving_ground") or "proving_ground").strip(),
            default_weapon=str(data.get("default_weapon", "grenner_p9") or "grenner_p9").strip(),
        )

    def to_dict(self, redact_secrets: bool = False) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        if redact_secrets:
            if self.ftp_password:
                d["ftp_password"] = "******"
            if self.update_seed:
                d["update_seed"] = (
                    self.update_seed[:6] + "..." + self.update_seed[-6:]
                    if len(self.update_seed) == 64
                    else "******"
                )
        return d


def get_config_path() -> Path:
    override = os.environ.get("IRON_FRONT_CONFIG_FILE", "").strip()
    return Path(override) if override else DEFAULT_CONFIG_PATH


def load_server_config(path: Path | None = None) -> ServerConfig:
    cfg_path = path or get_config_path()
    data: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            log.exception("could not parse %s; falling back to environment defaults", cfg_path)

    # Seed with environment fallbacks where file has missing/empty fields
    env_update_url = os.environ.get("IRON_FRONT_UPDATE_URL", "").strip()
    env_update_seed = os.environ.get("IRON_FRONT_UPDATE_SEED", "").strip()
    env_ftp_host = os.environ.get("IRON_FRONT_FTP_HOST", "").strip()
    env_ftp_port = os.environ.get("IRON_FRONT_FTP_PORT", "").strip()
    env_ftp_user = os.environ.get("IRON_FRONT_FTP_USER", "").strip()
    env_ftp_pass = os.environ.get("IRON_FRONT_FTP_PASS", "").strip()
    env_ftp_dir = os.environ.get("IRON_FRONT_FTP_DIR", "").strip()
    env_ftp_tls = os.environ.get("IRON_FRONT_FTP_TLS", "").strip().lower() in ("1", "true", "yes")

    raw_owners = os.environ.get("IRON_FRONT_OWNER_USERNAMES", "").strip()
    env_owners = [u.strip() for u in raw_owners.split(",") if u.strip()]

    combined = {
        "update_url": data.get("update_url") or env_update_url,
        "update_seed": data.get("update_seed") or env_update_seed,
        "ftp_host": data.get("ftp_host") or env_ftp_host,
        "ftp_port": data.get("ftp_port") or (int(env_ftp_port) if env_ftp_port else 21),
        "ftp_user": data.get("ftp_user") or (env_ftp_user or "anonymous"),
        "ftp_password": data.get("ftp_password") or env_ftp_pass,
        "ftp_dir": data.get("ftp_dir") or (env_ftp_dir or "/"),
        "ftp_tls": data.get("ftp_tls", env_ftp_tls),
        "owner_usernames": data.get("owner_usernames") or env_owners,
        "default_map": data.get("default_map") or os.environ.get("IRON_FRONT_MAP_NAME", "proving_ground"),
        "default_weapon": data.get("default_weapon") or os.environ.get("IRON_FRONT_DEFAULT_WEAPON", "grenner_p9"),
    }
    return ServerConfig.from_dict(combined)


def save_server_config(config: ServerConfig, path: Path | None = None) -> None:
    cfg_path = path or get_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cfg_path.with_suffix(".tmp")
    data = json.dumps(config.to_dict(redact_secrets=False), indent=2, sort_keys=True) + "\n"
    tmp_path.write_text(data, encoding="utf-8")
    tmp_path.replace(cfg_path)
    log.info("server configuration saved to %s", cfg_path)


def generate_new_signing_seed() -> str:
    """Generates a random 32-byte Ed25519 signing seed as a 64-character hex string."""
    return SigningKey.generate().encode().hex()
