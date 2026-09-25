from __future__ import annotations

from iron_front.server.config import (
    ServerConfig,
    generate_new_signing_seed,
    load_server_config,
    save_server_config,
)


def test_server_config_defaults():
    cfg = ServerConfig()
    assert cfg.default_map == "proving_ground"
    assert cfg.default_weapon == "grenner_p9"
    assert cfg.ftp_port == 21
    assert cfg.ftp_user == "anonymous"
    assert cfg.ftp_dir == "/"
    assert cfg.ftp_tls is False


def test_save_and_load_server_config(tmp_path):
    config_file = tmp_path / "server_config.json"

    cfg = ServerConfig(
        update_url="https://updates.ironfront.net",
        update_seed="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        ftp_host="ftp.ironfront.net",
        ftp_port=2121,
        ftp_user="deployer",
        ftp_password="secretpassword",
        ftp_dir="/game_updates",
        ftp_tls=True,
        owner_usernames=["henry", "admin"],
        default_map="urban_combat",
        default_weapon="berkel_ar15",
    )

    save_server_config(cfg, config_file)
    assert config_file.is_file()

    loaded = load_server_config(config_file)
    assert loaded.update_url == "https://updates.ironfront.net"
    assert loaded.update_seed == "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    assert loaded.ftp_host == "ftp.ironfront.net"
    assert loaded.ftp_port == 2121
    assert loaded.ftp_user == "deployer"
    assert loaded.ftp_password == "secretpassword"
    assert loaded.ftp_dir == "/game_updates"
    assert loaded.ftp_tls is True
    assert loaded.owner_usernames == ["henry", "admin"]
    assert loaded.default_map == "urban_combat"
    assert loaded.default_weapon == "berkel_ar15"


def test_load_server_config_environment_fallback(tmp_path, monkeypatch):
    config_file = tmp_path / "non_existent_config.json"

    monkeypatch.setenv("IRON_FRONT_UPDATE_URL", "https://env.updates.net")
    monkeypatch.setenv("IRON_FRONT_FTP_HOST", "env.ftp.net")
    monkeypatch.setenv("IRON_FRONT_OWNER_USERNAMES", "bob, alice")

    loaded = load_server_config(config_file)
    assert loaded.update_url == "https://env.updates.net"
    assert loaded.ftp_host == "env.ftp.net"
    assert loaded.owner_usernames == ["bob", "alice"]


def test_generate_new_signing_seed():
    seed = generate_new_signing_seed()
    assert isinstance(seed, str)
    assert len(seed) == 64
    int(seed, 16)  # Verify valid hex


def test_redact_secrets():
    cfg = ServerConfig(
        ftp_password="supersecretpassword",
        update_seed="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    redacted = cfg.to_dict(redact_secrets=True)
    assert redacted["ftp_password"] == "******"
    assert redacted["update_seed"] == "012345...abcdef"
