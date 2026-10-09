"""FMOD file I/O routed into the sealed sound archive (Phase 2.7).

`SoundPack` (common/soundpack.py) decrypts bytes; this module is the
shim that lets FMOD believe it opened a normal file. Attaching
PackFileServer.fmod_* via System.set_file_system replaces FMOD's native
file I/O for *everything*, so the server serves two kinds of names:

  - `ifp://<entry>` (common/soundpack.PACK_URI_PREFIX): decrypted from
    the archive -- the production path, so the shipped client plays the
    library straight out of sounds.dat and never unpacks it to disk.
  - anything else: served from the real filesystem -- dev boxes running
    unpacked keep working unchanged, and raw paths remain playable with
    the pack attached.

The pure routing logic (open/read/seek/close against plain ints and
bytes) is separated from the ctypes-facing wrappers so it's unit-testable
on a box with no FMOD DLL; the wrappers are thin translations of the
callback signatures (pyfmodex.callback_prototypes) and are only exercised
by a live FMOD -- same split as the rest of the audio stack.
"""

from __future__ import annotations

import ctypes
import itertools
import logging
import os
from pathlib import Path

from iron_front.common.soundpack import PACK_URI_PREFIX, PackFileStream, SoundPack, SoundPackError

log = logging.getLogger("iron_front.client.audio.pack_file_system")

# FMOD_RESULT values (pyfmodex.enums.RESULT) -- duplicated as plain ints
# so this module stays importable on boxes where pyfmodex can't load its
# DLL (the enum import happens inside pyfmodex, which loads fmod.dll at
# import time).
FMOD_OK = 0
FMOD_ERR_FILE_BAD = 13
FMOD_ERR_FILE_EOF = 16
FMOD_ERR_FILE_NOTFOUND = 18


# Keep these definitions aligned with FMOD 2.03's C API.  pyfmodex 0.7.2's
# FILE_OPEN_CALLBACK incorrectly inserts a uint between ``filesize`` and
# ``handle``; using System.set_file_system therefore shifts the last arguments,
# gives our callback a null handle pointer, and makes every packed sound fail
# with FMOD_ERR_FILE_BAD.  attach() calls the native function through
# FmodObject._call_fmod so the broken pyfmodex callback wrapper is bypassed.
# The callback objects are retained because FMOD stores their addresses.
_CALLBACK_FACTORY = ctypes.WINFUNCTYPE if os.name == "nt" else ctypes.CFUNCTYPE
_FILE_OPEN_CALLBACK = _CALLBACK_FACTORY(
    ctypes.c_int,
    ctypes.c_char_p,
    ctypes.POINTER(ctypes.c_uint),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.c_void_p,
)
_FILE_CLOSE_CALLBACK = _CALLBACK_FACTORY(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_FILE_READ_CALLBACK = _CALLBACK_FACTORY(
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_uint,
    ctypes.POINTER(ctypes.c_uint),
    ctypes.c_void_p,
)
_FILE_SEEK_CALLBACK = _CALLBACK_FACTORY(
    ctypes.c_int, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p
)


class PackFileServer:
    """One archive attached to one audio engine."""

    def __init__(self, pack: SoundPack) -> None:
        self.pack = pack
        self._streams: dict[int, PackFileStream | _DiskFileStream] = {}
        self._next_handle = itertools.count(1)
        self._fmod_callbacks: tuple[object, ...] | None = None

    # -- pure routing (unit-testable without FMOD) -----------------------

    def open_entry(self, name: str) -> tuple[int, int]:
        """Open `name` (a pack URI or a real path); returns (handle,
        size). Raises SoundPackError/FileNotFoundError for a bad name, so
        the FMOD wrapper can translate to the right result code."""
        if name.startswith(PACK_URI_PREFIX):
            entry = name[len(PACK_URI_PREFIX) :]
            stream: PackFileStream | _DiskFileStream = self.pack.open_stream(entry)
        else:
            stream = _DiskFileStream(name)
        handle = next(self._next_handle)
        self._streams[handle] = stream
        return handle, stream.size

    def read_handle(self, handle: int, count: int) -> bytes:
        stream = self._streams.get(handle)
        if stream is None:
            raise SoundPackError(f"read on unknown handle {handle}")
        return stream.read(count)

    def seek_handle(self, handle: int, position: int) -> None:
        stream = self._streams.get(handle)
        if stream is None:
            raise SoundPackError(f"seek on unknown handle {handle}")
        stream.seek(position)

    def close_handle(self, handle: int) -> None:
        self._streams.pop(handle, None)

    # -- FMOD callback wrappers (thin; exercised only by a live FMOD) ----
    # Signatures mirror FMOD 2.03's FILE_* callback types:
    #   open:  (name: bytes, filesize*, handle**, userdata)
    #   close: (handle, userdata)
    #   read:  (handle, buffer, sizebytes, bytesread*, userdata)
    #   seek:  (handle, pos, userdata)

    def fmod_open(self, name, filesize, handle, _userdata) -> int:
        try:
            opened_name = name.decode("utf-8", "surrogateescape")
            fm_handle, size = self.open_entry(opened_name)
        except (SoundPackError, FileNotFoundError, OSError):
            log.warning("sound file not served by pack or disk: %r", name)
            return FMOD_ERR_FILE_NOTFOUND
        except UnicodeDecodeError:
            return FMOD_ERR_FILE_BAD
        filesize[0] = size
        handle[0] = fm_handle
        return FMOD_OK

    def fmod_close(self, handle, _userdata) -> int:
        self.close_handle(handle)
        return FMOD_OK

    def fmod_read(self, handle, buffer, sizebytes, bytesread, _userdata) -> int:
        try:
            data = self.read_handle(handle, sizebytes)
        except SoundPackError:
            bytesread[0] = 0
            return FMOD_ERR_FILE_BAD
        if not data:
            bytesread[0] = 0
            return FMOD_ERR_FILE_EOF
        ctypes.memmove(buffer, data, len(data))
        bytesread[0] = len(data)
        return FMOD_ERR_FILE_EOF if len(data) < sizebytes else FMOD_OK

    def fmod_seek(self, handle, pos, _userdata) -> int:
        try:
            self.seek_handle(handle, pos)
        except SoundPackError:
            return FMOD_ERR_FILE_BAD
        return FMOD_OK

    def attach(self, system: object) -> None:
        """Route this engine's file I/O through the pack. Blocking I/O
        configuration: open/close/read/seek set, async pair null."""
        callbacks = (
            _FILE_OPEN_CALLBACK(self.fmod_open),
            _FILE_CLOSE_CALLBACK(self.fmod_close),
            _FILE_READ_CALLBACK(self.fmod_read),
            _FILE_SEEK_CALLBACK(self.fmod_seek),
        )

        # FMOD calls these long after this method returns. Retain the ctypes
        # trampolines on the server for the full audio-engine lifetime.
        self._fmod_callbacks = callbacks
        system._call_fmod(
            "FMOD_System_SetFileSystem",
            *callbacks,
            ctypes.c_void_p(),
            ctypes.c_void_p(),
            -1,
        )


class _DiskFileStream:
    """The raw-directory fallback, behind the same read/seek/size shape
    as PackFileStream -- one code path in the callbacks for both."""

    def __init__(self, path: str) -> None:
        # Real files are read whole for the same reason entries are:
        # opens happen once per sound (engine cache), SFX are small, and
        # a plain bytes buffer keeps the read callback branch-free.
        self._data = Path(path).read_bytes()
        self._position = 0
        self.size = len(self._data)

    def read(self, count: int) -> bytes:
        out = self._data[self._position : self._position + count]
        self._position += len(out)
        return out

    def seek(self, position: int) -> None:
        self._position = max(0, min(position, len(self._data)))


def open_server_from_env(
    pack_path_env: str | None = None, key_env: str | None = None
) -> PackFileServer | None:
    """A PackFileServer for the archive named by the environment, or None
    (dev box: no pack configured, or the key/file is wrong -- the raw
    sounds/ directory keeps working)."""
    from iron_front.common import soundpack

    path = os.environ.get(pack_path_env or soundpack.DEFAULT_PACK_PATH_ENV, "")
    if not path or not Path(path).is_file():
        return None
    key = os.environ.get(key_env or soundpack.DEFAULT_KEY_ENV, "")
    if not key:
        return None
    try:
        pack = SoundPack(path, key)
    except SoundPackError:
        log.warning("sound archive at %s could not be opened; using raw sounds/", path)
        return None
    return PackFileServer(pack)
