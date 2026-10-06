"""Unit tests for client configuration, auto-login, and output device selection."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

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
    )
    cfg.save(config_file)

    assert config_file.exists()
    serialized = config_file.read_text(encoding="utf-8")
    assert "secret_password_123" not in serialized
    assert "password_protected" in serialized

    loaded = ClientConfig.load(config_file)
    assert loaded.username == "commander_fox"
    assert loaded.password == "secret_password_123"
    assert loaded.auto_login is True
    assert loaded.output_device_name == "Headphones (Realtek(R) Audio)"
    assert loaded.output_device_id == 1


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


def test_main_cli_arguments():
    from iron_front.client import main as client_main

    # Test parser options exist and parse properly
    with patch.object(
        sys,
        "argv",
        [
            "client",
            "--auto-login",
            "--set-account",
            "--host",
            "10.0.0.1",
            "--port",
            "9999",
        ],
    ), patch.object(client_main, "_maybe_update"), patch.object(
        client_main, "_attribution_splash"
    ), patch("iron_front.client.ui.shell.main") as mock_shell_main:
        client_main.main()
        mock_shell_main.assert_called_once_with(
            "10.0.0.1",
            9999,
            game_name=client_main.GAME_NAME,
            allow_auto_login=True,
            startup_auto_login=True,
            open_set_account=True,
        )


def test_main_uses_public_server_by_default():
    from iron_front.client import main as client_main

    assert client_main.NET_ADDRESS == "spacemangaming.vineyard.haus"
    assert client_main.NET_PORT == 5029


def test_main_configures_bundled_sound_pack(tmp_path, monkeypatch):
    from iron_front.client import main as client_main

    executable = tmp_path / "iron-front-client.exe"
    executable.write_bytes(b"")
    (tmp_path / "sounds.dat").write_bytes(b"packed")
    (tmp_path / "sound-pack.key").write_text("release-key", encoding="utf-8")
    monkeypatch.setattr(client_main.sys, "argv", [str(executable)])
    monkeypatch.delenv("IRON_FRONT_SOUNDS_DAT", raising=False)
    monkeypatch.delenv("IRON_FRONT_PACK_KEY", raising=False)

    client_main._configure_bundled_sound_pack()

    assert os.environ["IRON_FRONT_SOUNDS_DAT"] == str(tmp_path / "sounds.dat")
    assert os.environ["IRON_FRONT_PACK_KEY"] == "release-key"


def test_main_menu_contains_set_account():
    from iron_front.client.ui.shell import MAIN_MENU_ITEMS

    assert "Set Account" in MAIN_MENU_ITEMS
    assert "Log In" in MAIN_MENU_ITEMS
    assert "Register" in MAIN_MENU_ITEMS


def test_set_account_frame_saves_config(tmp_path, monkeypatch):
    import wx

    from iron_front.client.ui.shell import SetAccountFrame

    config_file = tmp_path / "spacemanproductions" / "ironfront" / "config.json"
    monkeypatch.setattr(
        "iron_front.client.config.get_client_config_path", lambda: config_file
    )

    _app = wx.GetApp() or wx.App(False)
    frame = SetAccountFrame(speech=None)

    frame.user_ctrl.SetValue("valkyrie_pilot")
    frame.pass_ctrl.SetValue("top_secret_pass")
    frame.auto_login_ctrl.SetValue(True)

    frame._save()

    assert config_file.exists()
    loaded = ClientConfig.load(config_file)
    assert loaded.username == "valkyrie_pilot"
    assert loaded.password == "top_secret_pass"
    assert loaded.auto_login is True
    frame.Destroy()
def test_main_menu_log_in_button_auto_login(tmp_path, monkeypatch):
    import wx

    from iron_front.client.ui.shell import MainMenuFrame

    config_file = tmp_path / "spacemanproductions" / "ironfront" / "config.json"
    monkeypatch.setattr(
        "iron_front.client.config.get_client_config_path", lambda: config_file
    )

    # 1. When auto_login is False: opens LoginFrame
    cfg = ClientConfig(username="user1", password="pw1", auto_login=False)
    cfg.save(config_file)

    _app = wx.GetApp() or wx.App(False)
    mock_network = MagicMock()
    frame = MainMenuFrame(mock_network, speech=None, allow_auto_login=True)

    with patch.object(frame, "_open_login") as mock_open_login, patch.object(
        frame, "_do_auto_login"
    ) as mock_auto_login:
        frame._on_select("Log In")
        mock_open_login.assert_called_once_with("login")
        mock_auto_login.assert_not_called()

    # 2. When auto_login is True: calls _do_auto_login
    cfg.auto_login = True
    cfg.save(config_file)

    with patch.object(frame, "_open_login") as mock_open_login, patch.object(
        frame, "_do_auto_login"
    ) as mock_auto_login:
        frame._on_select("Log In")
        mock_auto_login.assert_called_once()
        mock_open_login.assert_not_called()

    frame.Destroy()
