"""Updater core (Phase 6.1/6.2): signed manifests, version compare,
package download/verify/apply, and the narrated end-to-end flow -- run
against a local HTTP server; nothing here touches a real update host."""

import hashlib
import http.server
import itertools
import json
import threading
import zipfile
from pathlib import Path

import pytest
from nacl.signing import SigningKey, VerifyKey

from iron_front.client.update import (
    ReleaseManifest,
    UpdateConfig,
    UpdateError,
    UpdateNetworkError,
    UpdateSecurityError,
    apply_update,
    download_package,
    is_newer,
    manifest_from_json,
    manifest_to_json,
    run_update_flow,
    sign_manifest,
    verify_package,
)


@pytest.fixture
def signing_key() -> SigningKey:
    return SigningKey(bytes.fromhex("11" * 32))


@pytest.fixture
def host(tmp_path, signing_key):
    """A stdlib HTTP server rooted at tmp_path, serving whatever the
    test wrote there; yields the base URL."""

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = lambda *args, **kwargs: Quiet(*args, directory=str(tmp_path), **kwargs)
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    thread.join(timeout=5)


def publish(host, tmp_path, signing_key, manifest: ReleaseManifest) -> str:
    """Write manifest + sig + package into the served root, return URL."""
    data = manifest_to_json(manifest)
    (tmp_path / "manifest.json").write_bytes(data)
    (tmp_path / "manifest.json.sig").write_text(sign_manifest(data, "11" * 32))
    package = tmp_path / "update_package.zip"
    if not package.exists():
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("placeholder.bin", b"placeholder")
    return f"{host}/update_package.zip"


def make_manifest(url: str, size: int, version: str = "9.9.9", sha: str | None = None):
    return ReleaseManifest(
        version=version,
        url=url,
        sha256=sha or ("ab" * 32),
        size=size,
        changelog="Test release",
    )


# -- manifest parsing (6.2) ------------------------------------------------


def test_manifest_roundtrips_through_the_signed_encoding():
    manifest = make_manifest("https://x/y.zip", 10)
    assert manifest_from_json(manifest_to_json(manifest)) == manifest


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d.pop("sha256"),
        lambda d: d.update(size="big"),
        lambda d: d.update(sha256="ZZ" * 32),
        lambda d: d.update(changelog=None),
        lambda d: d.update(version=""),
    ],
)
def test_a_mutated_manifest_is_refused(mutation):
    doc = json.loads(manifest_to_json(make_manifest("https://x/y.zip", 10)))
    mutation(doc)
    with pytest.raises(UpdateError):
        manifest_from_json(json.dumps(doc).encode())


# -- signatures (6.2: the donors had none) ---------------------------------


def test_tampered_manifest_fails_signature(signing_key):
    from iron_front.client.update import verify_manifest_signature

    original = make_manifest("https://x/y.zip", 10)
    data = manifest_to_json(original)
    tampered = manifest_to_json(
        ReleaseManifest(
            version=original.version,
            url=original.url,
            sha256=original.sha256,
            size=original.size,
            changelog="EVIL release",
        )
    )
    assert tampered != data  # different bytes, same shape
    signature = sign_manifest(data, "11" * 32)
    with pytest.raises(UpdateSecurityError):
        verify_manifest_signature(
            tampered, signature, signing_key.verify_key.encode().hex()
        )


def test_wrong_key_fails_signature():
    data = manifest_to_json(make_manifest("https://x/y.zip", 10))
    signature = sign_manifest(data, "22" * 32)
    from iron_front.client.update import verify_manifest_signature

    with pytest.raises(UpdateSecurityError):
        verify_manifest_signature(data, signature, "33" * 32)


# -- version compare -------------------------------------------------------


@pytest.mark.parametrize(
    ("candidate", "current", "expected"),
    [
        ("1.0.1", "1.0.0", True),
        ("1.10", "1.9", True),  # the string compare donors used gets this wrong
        ("1.2", "1.2.0", False),  # zero-padded equal
        ("0.1.0", "0.1.0", False),
        ("1.0", "1.0.1", False),
    ],
)
def test_is_newer(candidate, current, expected):
    assert is_newer(candidate, current) is expected


def test_garbage_version_is_an_update_error():
    with pytest.raises(UpdateError):
        is_newer("1.2.beta3", "1.0")


# -- download + verify -----------------------------------------------------


def test_download_verifies_size_and_digest(host, tmp_path, signing_key):
    package = tmp_path / "update_package.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("game/readme.txt", b"hello")
    data = package.read_bytes()
    manifest = make_manifest(
        f"{host}/update_package.zip", len(data), sha=hashlib.sha256(data).hexdigest()
    )
    dest = tmp_path / "downloaded.zip"
    download_package(manifest.url, dest, manifest.size)
    verify_package(dest, manifest)

    with pytest.raises(UpdateSecurityError):
        verify_package(dest, make_manifest(manifest.url, len(data), sha="cd" * 32))


def test_truncated_download_is_refused(host, tmp_path, signing_key):
    (tmp_path / "update_package.zip").write_bytes(b"only part of it")
    with pytest.raises(UpdateNetworkError):
        download_package(f"{host}/update_package.zip", tmp_path / "d.zip", 9999)
    assert not (tmp_path / "d.zip").exists()  # partial file cleaned up


def test_download_reports_whole_percent_steps(host, tmp_path, signing_key):
    payload = b"x" * 100_000
    (tmp_path / "update_package.zip").write_bytes(payload)
    reported: list[int] = []
    download_package(
        f"{host}/update_package.zip", tmp_path / "d.zip", len(payload), on_percent=reported.append
    )
    assert reported[-1] == 100
    assert len(reported) <= 11  # 10% steps, not a percent flood
    assert all(later - earlier >= 10 for earlier, later in itertools.pairwise(reported))


# -- apply -----------------------------------------------------------------


def test_apply_merges_and_backs_up_replaced_files(tmp_path):
    (tmp_path / "game").mkdir()
    (tmp_path / "game" / "core.exe").write_bytes(b"old core")
    package = tmp_path / "pkg.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("game/core.exe", b"new core")
        archive.writestr("game/new.txt", b"added")
    installed = apply_update(package, tmp_path)
    assert sorted(installed) == ["game/core.exe", "game/new.txt"]
    assert (tmp_path / "game" / "core.exe").read_bytes() == b"new core"
    assert (tmp_path / "game" / "core.exe.old").read_bytes() == b"old core"
    assert (tmp_path / "game" / "new.txt").read_bytes() == b"added"


@pytest.mark.parametrize("name", ["../escape.txt", "a/../../escape.txt", "/abs.txt", "C:\\evil.txt"])
def test_zip_slip_entries_are_refused(tmp_path, name):
    package = tmp_path / "evil.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr(name, b"evil")
    with pytest.raises(UpdateSecurityError):
        apply_update(package, tmp_path)
    assert not (tmp_path.parent / "escape.txt").exists()


# -- the flow (6.1: every step narrated) -----------------------------------


def test_full_flow_narrates_each_step_and_applies(tmp_path, host, signing_key):
    install = tmp_path / "install"
    install.mkdir()
    (install / "app.exe").write_bytes(b"v1")
    package = tmp_path / "update_package.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("app.exe", b"v2")
        archive.writestr("sounds/new.ogg", b"ogg")
    data = package.read_bytes()
    url = f"{host}/update_package.zip"
    publish(host, tmp_path, signing_key, make_manifest(url, len(data), sha=hashlib.sha256(data).hexdigest()))

    spoken: list[str] = []
    relaunched: list[bool] = []
    config = UpdateConfig(
        base_url=host,
        pubkey_hex=signing_key.verify_key.encode().hex(),
        current_version="0.1.0",
        relaunch=lambda: relaunched.append(True),
    )
    assert run_update_flow(config, spoken.append, target_dir=install) is True
    assert (install / "app.exe").read_bytes() == b"v2"
    assert (install / "app.exe.old").read_bytes() == b"v1"
    assert relaunched == [True]
    text = " ".join(spoken)
    for step in ("Checking for updates", "available", "Downloading", "Verifying", "Installing", "Restarting"):
        assert step in text


def test_up_to_date_flow_does_not_download(tmp_path, host, signing_key):
    publish(host, tmp_path, signing_key, make_manifest(f"{host}/x.zip", 1, version="0.0.1"))
    spoken: list[str] = []
    config = UpdateConfig(
        base_url=host,
        pubkey_hex=signing_key.verify_key.encode().hex(),
        current_version="0.1.0",
        relaunch=lambda: pytest.fail("must not relaunch"),
    )
    assert run_update_flow(config, spoken.append, target_dir=tmp_path) is False
    assert any("up to date" in line for line in spoken)


def test_forge_manifest_means_no_update(tmp_path, host):
    """A forger controls the update host but not the signing key: the
    pinned key refuses the manifest and the game starts anyway."""
    (tmp_path / "manifest.json").write_bytes(manifest_to_json(make_manifest(f"{host}/x.zip", 1)))
    (tmp_path / "manifest.json.sig").write_text("de" * 64)
    spoken: list[str] = []
    config = UpdateConfig(
        base_url=host,
        current_version="0.1.0",
        relaunch=lambda: pytest.fail("must not relaunch"),
    )
    assert run_update_flow(config, spoken.append, target_dir=tmp_path) is False
    assert any("signature" in line.lower() for line in spoken)


def test_unreachable_host_starts_the_game_anyway(tmp_path):
    spoken: list[str] = []
    config = UpdateConfig(
        base_url="http://127.0.0.1:1",  # nothing listens on port 1
        relaunch=lambda: pytest.fail("must not relaunch"),
    )
    assert run_update_flow(config, spoken.append, target_dir=tmp_path) is False
    assert any("starting anyway" in line for line in spoken)


def test_disabled_updater_is_a_no_op(tmp_path):
    spoken: list[str] = []
    config = UpdateConfig(base_url="", relaunch=lambda: pytest.fail("must not relaunch"))
    assert run_update_flow(config, spoken.append, target_dir=tmp_path) is False
    assert spoken == []


def test_from_env_reads_the_three_variables():
    config = UpdateConfig.from_env(
        {
            "IRON_FRONT_UPDATE_URL": " https://updates.example.com/if/ ",
            "IRON_FRONT_UPDATE_PUBKEY": "aa" * 32,
            "IRON_FRONT_APP_VERSION": "9.9.9",
        }
    )
    assert config.base_url == "https://updates.example.com/if/"  # fetch_manifest strips the slash
    assert config.pubkey_hex == "aa" * 32
    assert config.current_version == "9.9.9"


def test_the_pinned_release_key_is_a_real_verify_key():
    """The pubkey shipped in common/version.py must construct as an
    Ed25519 verify key, so a rotation typo fails here and not in the
    field with every update refused."""
    from iron_front.common.version import RELEASE_PUBKEY

    assert len(RELEASE_PUBKEY) == 64
    VerifyKey(bytes.fromhex(RELEASE_PUBKEY))


# -- the publisher tool (6.2's other half) ---------------------------------


def test_publish_tool_output_verifies_with_the_client(tmp_path):
    """The bytes tools/publish_release.py writes are the exact bytes
    fetch_manifest() verifies on the other side -- the seam between
    publisher and updater is byte-exact, not merely JSON-compatible."""
    import os
    import subprocess
    import sys

    from iron_front.client.update import verify_manifest_signature

    app = tmp_path / "app"
    app.mkdir()
    (app / "app.exe").write_bytes(b"bin")
    out = tmp_path / "dist"
    env = {
        **os.environ,
        "IRON_FRONT_UPDATE_SEED": "44" * 32,
        "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
    }
    proc = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve().parents[2] / "tools" / "publish_release.py"),
            "--dir",
            str(app),
            "--version",
            "0.2.0",
            "--url",
            "https://updates.example.com/if-0.2.0.zip",
            "--out",
            str(out),
            "--changelog",
            "stuff and things",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    manifest_bytes = (out / "manifest.json").read_bytes()
    manifest = manifest_from_json(manifest_bytes)
    assert manifest.version == "0.2.0"
    assert manifest.changelog == "stuff and things"
    signature = (out / "manifest.json.sig").read_text().strip()
    verify_key = SigningKey(bytes.fromhex("44" * 32)).verify_key.encode().hex()
    verify_manifest_signature(manifest_bytes, signature, verify_key)  # must not raise
    # and the packaged zip is the manifest's checksum:
    verify_package(out / "if-0.2.0.zip", manifest)
