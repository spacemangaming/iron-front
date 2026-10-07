"""PackFileServer routing (Phase 2.7): the pure open/read/seek/close
logic against plain values, plus the ctypes-facing FMOD wrappers driven
with real ctypes pointers -- everything except the live FMOD call
itself, which needs Windows + the vendored DLLs (verified separately).
"""

from __future__ import annotations

import ctypes
import gc
import weakref

import pytest

from iron_front.client.audio.pack_file_system import (
    FMOD_ERR_FILE_NOTFOUND,
    FMOD_OK,
    PackFileServer,
)
from iron_front.common.soundpack import PACK_URI_PREFIX, PackWriter, SoundPack

KEY = "correct horse battery staple"
ENTRY_BODY = b"OggS-fake-helicopter-loop" * 40


@pytest.fixture
def pack(tmp_path):
    src = tmp_path / "sounds"
    src.mkdir()
    (src / "heli.ogg").write_bytes(ENTRY_BODY)
    (src / "disk-only.wav").write_bytes(b"raw-directory-file" * 10)
    packed = tmp_path / "sounds.dat"
    PackWriter(KEY).pack_directory(src, packed)
    return SoundPack(packed, KEY)


def test_pack_uris_decrypt_from_the_archive(pack):
    server = PackFileServer(pack)
    handle, size = server.open_entry(f"{PACK_URI_PREFIX}heli.ogg")
    assert size == len(ENTRY_BODY)
    assert server.read_handle(handle, 10) == ENTRY_BODY[:10]
    server.seek_handle(handle, 20)
    assert server.read_handle(handle, 5) == ENTRY_BODY[20:25]
    server.close_handle(handle)


def test_plain_paths_fall_through_to_disk(pack, tmp_path):
    server = PackFileServer(pack)
    handle, size = server.open_entry(str(tmp_path / "sounds" / "disk-only.wav"))
    assert size == len(b"raw-directory-file" * 10)
    assert server.read_handle(handle, 3) == b"raw"
    server.close_handle(handle)


def test_unknown_entry_raises(pack):
    server = PackFileServer(pack)
    with pytest.raises(Exception, match="no entry named"):
        server.open_entry(f"{PACK_URI_PREFIX}missing.ogg")


def test_handles_are_independent(pack):
    server = PackFileServer(pack)
    a, _ = server.open_entry(f"{PACK_URI_PREFIX}heli.ogg")
    b, _ = server.open_entry(f"{PACK_URI_PREFIX}heli.ogg")
    server.seek_handle(a, 10)
    assert server.read_handle(b, 4) == ENTRY_BODY[:4]  # b unaffected by a's seek
    assert server.read_handle(a, 4) == ENTRY_BODY[10:14]


def test_reads_on_closed_handles_raise(pack):
    server = PackFileServer(pack)
    handle, _ = server.open_entry(f"{PACK_URI_PREFIX}heli.ogg")
    server.close_handle(handle)
    with pytest.raises(Exception, match="unknown handle"):
        server.read_handle(handle, 1)


# --- FMOD wrapper signatures (real ctypes, no DLL) ---------------------------


def test_fmod_open_serves_size_and_handle(pack):
    server = PackFileServer(pack)
    filesize = ctypes.pointer(ctypes.c_uint(0))
    handle = ctypes.pointer(ctypes.c_void_p(0))
    result = server.fmod_open(b"ifp://heli.ogg", filesize, 0, handle, None)
    assert result == FMOD_OK
    assert filesize[0] == len(ENTRY_BODY)
    assert handle[0] is not None and handle[0] > 0  # a nonzero int handle


def test_fmod_open_reports_not_found_for_unknown_names(pack):
    server = PackFileServer(pack)
    filesize = ctypes.pointer(ctypes.c_uint(0))
    handle = ctypes.pointer(ctypes.c_void_p(0))
    assert (
        server.fmod_open(b"ifp://missing.ogg", filesize, 0, handle, None) == FMOD_ERR_FILE_NOTFOUND
    )


def test_fmod_read_writes_bytes_into_the_target_buffer(pack):
    server = PackFileServer(pack)
    handle_ptr = ctypes.pointer(ctypes.c_void_p(0))
    filesize = ctypes.pointer(ctypes.c_uint(0))
    server.fmod_open(b"ifp://heli.ogg", filesize, 0, handle_ptr, None)
    fm_handle = handle_ptr[0]

    buffer = ctypes.create_string_buffer(8)
    bytesread = ctypes.pointer(ctypes.c_uint(0))
    result = server.fmod_read(fm_handle, buffer, 8, bytesread, None)
    assert result == FMOD_OK
    assert bytesread[0] == 8
    assert buffer.raw == ENTRY_BODY[:8]

    # A short read at end-of-file reports EOF with zero bytes read.
    server.fmod_seek(fm_handle, len(ENTRY_BODY), None)
    result = server.fmod_read(fm_handle, buffer, 8, bytesread, None)
    assert bytesread[0] == 0
    assert result != FMOD_OK  # FMOD_ERR_FILE_EOF

    # Read past a mid-file seek lands at the right payload offset.
    server.fmod_seek(fm_handle, 12, None)
    server.fmod_read(fm_handle, buffer, 4, bytesread, None)
    assert buffer.raw[:4] == ENTRY_BODY[12:16]


def test_attach_wires_all_four_callbacks(pack):
    server = PackFileServer(pack)

    class FakeSystem:
        def __init__(self) -> None:
            self.args = None

        def set_file_system(self, *args) -> None:
            self.args = args

    system = FakeSystem()
    server.attach(system)
    assert len(system.args) == 6
    assert all(isinstance(address, int) and address > 0 for address in system.args[:4])
    assert system.args[4:] == (0, 0)
    assert server._fmod_callbacks is not None
    for callback, address in zip(server._fmod_callbacks, system.args[:4], strict=True):
        # This is what pyfmodex does internally. Passing the retained callback
        # itself would create a short-lived second trampoline; its integer
        # address instead resolves back to the retained trampoline.
        rewrapped = type(callback)(address)
        assert ctypes.cast(rewrapped, ctypes.c_void_p).value == address

    # ctypes rejects None for these function-pointer arguments on Python 3.12,
    # which was the packaged-client crash. Integer zero is a valid null pointer.
    null_callback_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
    null_callback_type(system.args[4])
    null_callback_type(system.args[5])

    # FMOD retains callback addresses after set_file_system returns, so the
    # owning PackFileServer must keep the ctypes trampolines alive.
    callback_ref = weakref.ref(server._fmod_callbacks[0])
    gc.collect()
    assert callback_ref() is not None
