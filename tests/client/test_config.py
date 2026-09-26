"""Unit tests for client configuration, auto-login, and output device selection."""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from iron_front.client.config import (
    ClientConfig,
    get_client_config_dir,
    get_client_config_path,
    resolve_output_device_driver_id,
)


def test_client_config_path_under_appdata(monkeypatch):
    fake_appdata = r"C:\FakeUser\AppData\Roaming"
    monkeypatch.setenv("APPDATA", fake_appdata)
    expected_dir = Path(fake_appdata) / "spacemanproductions" / "ironfront"
    expected_path = expected_dir / "config.json"

    assert get_client_config_dir() == expected_dir
    assert get_client_config_path() == expected_path


def test_client_config_default_values():
    cfg = ClientConfig()
    assert cfg.username == ""
    assert cfg.password == ""
    assert cfg.auto_login is False
    assert cfg.output_device_name is None
    assert cfg.output_device_id is None


def test_client_config_save_and_load(tmp_path):
    config_file = tmp_path / "spacemanproductions" / "ironfront" / "config.json"

    cfg = ClientConfig(
        username="commander_fox",
        password="secret_password_123",
        auto_login=True,
        output_device_name="Headphones (Realtek(R) Audio)",
        output_device_id=1,
        host="game.ironfront.net",
        port=9999,
    )
    cfg.save(config_file)

    assert config_file.exists()

    loaded = ClientConfig.load(config_file)
    assert loaded.username == "commander_fox"
    assert loaded.password == "secret_password_123"
    assert loaded.auto_login is True
    assert loaded.output_device_name == "Headphones (Realtek(R) Audio)"
    assert loaded.output_device_id == 1
    assert loaded.host == "game.ironfront.net"
    assert loaded.port == 9999


def test_client_config_load_nonexistent_returns_defaults(tmp_path):
    absent = tmp_path / "does_not_exist.json"
    loaded = ClientConfig.load(absent)
    assert loaded.username == ""
    assert loaded.auto_login is False


def test_resolve_output_device_driver_id_exact_match():
    devices = [
        (0, "Primary Sound Driver"),
        (1, "Headphones (Realtek(R) Audio)"),
        (2, "Speakers (High Definition Audio)"),
    ]
    cfg = ClientConfig(output_device_name="Headphones (Realtek(R) Audio)")
    assert resolve_output_device_driver_id(cfg, devices) == 1


def test_resolve_output_device_driver_id_substring_match():
    devices = [
        (0, "Primary Sound Driver"),
        (1, "Headphones (Realtek(R) Audio)"),
        (2, "Speakers (High Definition Audio)"),
    ]
    cfg = ClientConfig(output_device_name="Speakers")
    assert resolve_output_device_driver_id(cfg, devices) == 2


def test_resolve_output_device_driver_id_numeric_fallback():
    devices = [
        (0, "Device A"),
        (1, "Device B"),
    ]
    cfg = ClientConfig(output_device_name="Unmatched Name", output_device_id=1)
    assert resolve_output_device_driver_id(cfg, devices) == 1


def test_resolve_output_device_driver_id_none_if_no_devices():
    cfg = ClientConfig(output_device_name="Any")
    assert resolve_output_device_driver_id(cfg, []) is None
