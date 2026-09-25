from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from nacl.signing import SigningKey

from iron_front.server.ftp_publisher import (
    FtpConfig,
    package_and_publish_update,
    upload_files_to_ftp,
)
from iron_front.server.main import Server


def test_ftp_config_from_env(monkeypatch):
    monkeypatch.setenv("IRON_FRONT_FTP_HOST", "ftp.example.com")
    monkeypatch.setenv("IRON_FRONT_FTP_PORT", "2121")
    monkeypatch.setenv("IRON_FRONT_FTP_USER", "tester")
    monkeypatch.setenv("IRON_FRONT_FTP_PASS", "secret")
    monkeypatch.setenv("IRON_FRONT_FTP_DIR", "/releases")
    monkeypatch.setenv("IRON_FRONT_FTP_TLS", "true")

    config = FtpConfig.from_env()
    assert config.host == "ftp.example.com"
    assert config.port == 2121
    assert config.user == "tester"
    assert config.password == "secret"
    assert config.remote_dir == "/releases"
    assert config.use_tls is True


def test_upload_files_to_ftp():
    mock_ftp = MagicMock()
    mock_ftp_cls = MagicMock(return_value=mock_ftp)

    files = {"test.zip": b"zipcontent", "manifest.json": b'{"version":"1.0"}'}
    config = FtpConfig(
        host="127.0.0.1",
        port=21,
        user="user",
        password="pwd",
        remote_dir="/sub/dir",
        use_tls=False,
    )

    with patch("ftplib.FTP", mock_ftp_cls):
        uploaded = upload_files_to_ftp(files, config)

    assert uploaded == ["test.zip", "manifest.json"]
    mock_ftp.connect.assert_called_once_with("127.0.0.1", 21)
    mock_ftp.login.assert_called_once_with("user", "pwd")
    assert mock_ftp.storbinary.call_count == 2
    mock_ftp.quit.assert_called_once()


def test_package_and_publish_update():
    seed = SigningKey.generate().encode().hex()
    file_bytes = b"fake-update-binary-data"

    mock_ftp = MagicMock()
    mock_ftp_cls = MagicMock(return_value=mock_ftp)

    config = FtpConfig(host="test.host")

    with patch("ftplib.FTP", mock_ftp_cls):
        res = package_and_publish_update(
            file_bytes=file_bytes,
            filename="client.zip",
            version="1.2.3",
            update_type="client",
            changelog="Bug fixes",
            package_url="https://updates.test/if-1.2.3.zip",
            seed_hex=seed,
            ftp_config=config,
        )

    assert res["ok"] is True
    assert res["version"] == "1.2.3"
    assert res["remote_filename"] == "if-1.2.3.zip"
    assert res["manifest_name"] == "manifest.json"
    assert res["sig_name"] == "manifest.json.sig"
    assert "if-1.2.3.zip" in res["uploaded_files"]
    assert "manifest.json" in res["uploaded_files"]
    assert "manifest.json.sig" in res["uploaded_files"]


@pytest.mark.asyncio
async def test_server_broadcast_restart():
    server = Server()
    mock_conn = MagicMock()
    mock_conn.closed = False
    mock_conn.queue = MagicMock()

    server.clients[100] = mock_conn

    sent_announces = []

    async def fake_send_announce(eid, announce):
        sent_announces.append((eid, announce))

    server._send_announce = fake_send_announce

    await server.broadcast_restart(version="2.0.0", update_url="https://updates.test/2.0.0.zip")

    assert len(sent_announces) == 1
    eid, announce = sent_announces[0]
    assert eid == 100
    assert announce.kind == "server_restart"
    assert announce.priority == "critical"
    assert announce.data["version"] == "2.0.0"
    assert announce.data["restart_client"] is True
