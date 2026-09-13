"""Shared fixtures for update tests: a local HTTP server rooted at a
tmp dir, and the publish helper that writes manifest+sig+package into
it. Used by both the client (test_update.py) and server (test_server_
update.py) updater tests -- same wire format, same host behavior."""

import http.server
import threading
from http.server import ThreadingHTTPServer

import pytest
from nacl.signing import SigningKey

from iron_front.client.update import ReleaseManifest, manifest_to_json, sign_manifest


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def signing_key() -> SigningKey:
    return SigningKey(bytes.fromhex("11" * 32))


@pytest.fixture
def host(tmp_path, signing_key):
    """A stdlib HTTP server rooted at tmp_path; yields the base URL."""
    handler = lambda *args, **kwargs: _QuietHandler(
        *args, directory=str(tmp_path), **kwargs
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    thread.join(timeout=5)


@pytest.fixture
def publish(tmp_path, signing_key, host):
    """Write manifest + sig for `manifest` into the served root. The
    test puts the package zip itself at tmp_path/update_package.zip
    first; returns the package URL."""

    def _publish(manifest: ReleaseManifest) -> str:
        data = manifest_to_json(manifest)
        (tmp_path / "manifest.json").write_bytes(data)
        (tmp_path / "manifest.json.sig").write_text(sign_manifest(data, "11" * 32))
        return f"{host}/update_package.zip"

    return _publish
