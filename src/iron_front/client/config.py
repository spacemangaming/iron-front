"""Client configuration and persistence for Iron Front.

Manages persistent client settings stored in %APPDATA%\\spacemanproductions\\ironfront\\config.json,
including:
- Saved username and password
- Auto-login preference
- Preferred audio output device
- Network overrides
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("iron_front.client.config")


def get_client_config_dir() -> Path:
    """Return %APPDATA%\\spacemanproductions\\ironfront on Windows,
    falling back to ~/.config/spacemanproductions/ironfront on other platforms."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "spacemanproductions" / "ironfront"
    return Path.home() / ".config" / "spacemanproductions" / "ironfront"


def get_client_config_path() -> Path:
    return get_client_config_dir() / "config.json"


@dataclass
class ClientConfig:
    username: str = ""
    password: str = ""
    auto_login: bool = False
    output_device_name: str | None = None
    output_device_id: int | None = None
    host: str | None = None
    port: int | None = None

    @classmethod
    def load(cls, path: Path | None = None) -> ClientConfig:
        config_path = path or get_client_config_path()
        if not config_path.exists():
            return cls()
        try:
            with open(config_path, encoding="utf-8") as f:
                data = json.load(f)
            return cls(
                username=str(data.get("username", "")),
                password=str(data.get("password", "")),
                auto_login=bool(data.get("auto_login", False)),
                output_device_name=data.get("output_device_name"),
                output_device_id=data.get("output_device_id"),
                host=data.get("host"),
                port=data.get("port"),
            )
        except Exception:
            log.exception("failed to load client config from %s; using defaults", config_path)
            return cls()

    def save(self, path: Path | None = None) -> None:
        config_path = path or get_client_config_path()
        try:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = config_path.with_suffix(".tmp")
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(asdict(self), f, indent=2)
            temp_path.replace(config_path)
            log.info("saved client config to %s", config_path)
        except Exception:
            log.exception("failed to save client config to %s", config_path)


def get_available_audio_devices() -> list[tuple[int, str]]:
    """Return [(driver_id, name), ...] using FMOD if available, else empty list."""
    try:
        from iron_front.client.audio.engine import FMOD_AVAILABLE, FMOD_HEADER_VERSION
        from iron_front.client.dll_bootstrap import bootstrap
        import pyfmodex

        if not FMOD_AVAILABLE:
            bootstrap()

        system = pyfmodex.System(header_version=FMOD_HEADER_VERSION)
        devices: list[tuple[int, str]] = []
        for i in range(system.num_drivers):
            info = system.get_driver_info(i)
            name = (
                info.name.decode("utf-8", errors="replace")
                if isinstance(info.name, bytes)
                else str(info.name)
            )
            devices.append((i, name))
        system.close()
        system.release()
        return devices
    except Exception:
        log.debug("could not enumerate FMOD audio devices", exc_info=True)
        return []


def resolve_output_device_driver_id(
    config: ClientConfig, devices: list[tuple[int, str]] | None = None
) -> int | None:
    """Find the best matching FMOD driver ID for the configured output device."""
    if devices is None:
        devices = get_available_audio_devices()
    if not devices:
        return None

    # 1. Exact name match
    if config.output_device_name:
        target = config.output_device_name.strip().lower()
        for driver_id, name in devices:
            if name.strip().lower() == target:
                return driver_id

    # 2. Substring match
    if config.output_device_name:
        target = config.output_device_name.strip().lower()
        for driver_id, name in devices:
            dev_lower = name.lower()
            if target in dev_lower or dev_lower in target:
                return driver_id

    # 3. Numeric driver ID if valid
    if config.output_device_id is not None and 0 <= config.output_device_id < len(devices):
        return config.output_device_id

    return None
