"""Server updater (Phase 6.3): the same signed-manifest flow as the
client, with the server's narration and restart semantics -- plus the
owner-triggered staff action around it."""

import hashlib
import zipfile

from iron_front.client.update import ReleaseManifest
from iron_front.server.updater import (
    ServerUpdateConfig,
    run_server_update_flow,
)


def make_manifest(url: str, data: bytes, version: str = "9.9.9"):
    return ReleaseManifest(
        version=version,
        url=url,
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        changelog="Server fixes",
    )


def test_server_flow_applies_and_restarts(tmp_path, host, signing_key, publish):
    install = tmp_path / "install"
    install.mkdir()
    (install / "server.py").write_bytes(b"v1")
    package = tmp_path / "update_package.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("server.py", b"v2")
    publish(make_manifest(f"{host}/update_package.zip", package.read_bytes()))

    spoken: list[str] = []
    restarted: list[str] = []
    config = ServerUpdateConfig(
        base_url=host,
        pubkey_hex=signing_key.verify_key.encode().hex(),
        current_version="0.1.0",
        relaunch=lambda: restarted.append("reexec"),
    )
    assert (
        run_server_update_flow(
            config, spoken.append, target_dir=install, before_restart=restarted.append
        )
        is True
    )
    assert (install / "server.py").read_bytes() == b"v2"
    assert (install / "server.py.old").read_bytes() == b"v1"
    assert restarted == ["9.9.9", "reexec"]  # announce first, re-exec second
    assert any("Restarting" in line for line in spoken)


def test_server_flow_keeps_serving_when_the_host_is_dead(tmp_path):
    spoken: list[str] = []
    config = ServerUpdateConfig(
        base_url="http://127.0.0.1:1", relaunch=lambda: None
    )
    assert (
        run_server_update_flow(
            config, spoken.append, target_dir=tmp_path, before_restart=lambda v: None
        )
        is False
    )
    assert any("keeping the current build" in line for line in spoken)


def test_server_flow_ignores_same_version(tmp_path, host, signing_key, publish):
    publish(make_manifest(f"{host}/update_package.zip", b"x", version="0.1.0"))
    spoken: list[str] = []
    config = ServerUpdateConfig(
        base_url=host,
        pubkey_hex=signing_key.verify_key.encode().hex(),
        current_version="0.1.0",
        relaunch=lambda: None,
    )
    assert run_server_update_flow(config, spoken.append, target_dir=tmp_path) is False
    assert any("up to date" in line for line in spoken)


def test_server_flow_disabled_without_a_host(tmp_path):
    assert run_server_update_flow(
        ServerUpdateConfig(base_url=""), lambda _: None, target_dir=tmp_path
    ) is False
