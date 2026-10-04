"""Client configuration and persistence for Iron Front.

Manages persistent client settings stored in %APPDATA%\\spacemanproductions\\ironfront\\config.json,
including:
- Saved username and password
- Auto-login preference
- Preferred audio output device
- Network overrides
"""
from __future__ import annotations

import base64
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("iron_front.client.config")


def _protect_password(password: str) -> str:
    """Protect a password with the current Windows user's DPAPI key."""
    if not password:
        return ""
    if os.name != "nt":
        log.warning("password persistence is disabled outside Windows")
        return ""
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    raw = password.encode("utf-8")
    buffer = ctypes.create_string_buffer(raw)
    source = DataBlob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    protected = DataBlob()
    if not ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(source), None, None, None, None, 0, ctypes.byref(protected)
    ):
        raise ctypes.WinError()
    try:
        return base64.b64encode(ctypes.string_at(protected.data, protected.size)).decode("ascii")
    finally:
        ctypes.windll.kernel32.LocalFree(protected.data)


def _unprotect_password(value: str) -> str:
    if not value or os.name != "nt":
        return ""
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    raw = base64.b64decode(value, validate=True)
    buffer = ctypes.create_string_buffer(raw)
    source = DataBlob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    plaintext = DataBlob()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 0, ctypes.byref(plaintext)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(plaintext.data, plaintext.size).decode("utf-8")
    finally:
        ctypes.windll.kernel32.LocalFree(plaintext.data)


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
                password=(
                    _unprotect_password(str(data.get("password_protected", "")))
                    if data.get("password_protected")
                    else str(data.get("password", ""))  # one-time legacy migration
                ),
                auto_login=bool(data.get("auto_login", False)),
                output_device_name=data.get("output_device_name"),
                output_device_id=data.get("output_device_id"),
            )
        except Exception:
            log.exception("failed to load client config from %s; using defaults", config_path)
            return cls()

    def save(self, path: Path | None = None) -> None:
        config_path = path or get_client_config_path()
        try:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = config_path.with_suffix(".tmp")
            data = {
                "username": self.username,
                "password_protected": _protect_password(self.password),
                "auto_login": self.auto_login,
                "output_device_name": self.output_device_name,
                "output_device_id": self.output_device_id,
            }
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            temp_path.replace(config_path)
            log.info("saved client config to %s", config_path)
        except Exception:
            log.exception("failed to save client config to %s", config_path)


def get_available_audio_devices() -> list[tuple[int, str]]:
    """Return [(driver_id, name), ...] using FMOD if available, else empty list."""
    try:
        import pyfmodex

        from iron_front.client.audio.engine import FMOD_AVAILABLE, FMOD_HEADER_VERSION
        from iron_front.client.dll_bootstrap import bootstrap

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
