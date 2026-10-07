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


# pyfmodex wraps every value passed to System.set_file_system in one of these
# ctypes callback types.  In particular, it does not accept ``None`` for an
# unused callback on Python 3.12; a null function address must be passed as 0.
# Keep our own callback objects alive as well, because FMOD retains their
# addresses after set_file_system returns.
_CALLBACK_FACTORY = ctypes.WINFUNCTYPE if os.name == "nt" else ctypes.CFUNCTYPE
_FILE_OPEN_CALLBACK = _CALLBACK_FACTORY(
    ctypes.c_int,
    ctypes.c_char_p,
    ctypes.POINTER(ctypes.c_uint),
    ctypes.c_uint,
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
    # Signatures mirror pyfmodex.callback_prototypes' FILE_* types:
    #   open:  (name: bytes, filesize*, file_type: int, handle**, userdata)
    #   close: (handle, userdata)
    #   read:  (handle, buffer, sizebytes, bytesread*, userdata)
    #   seek:  (handle, pos, userdata)

    def fmod_open(self, name, filesize, _file_type, handle, _userdata) -> int:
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
        data = self.read_handle(handle, sizebytes)
        if not data:
            bytesread[0] = 0
            return FMOD_ERR_FILE_EOF
        ctypes.memmove(buffer, data, len(data))
        bytesread[0] = len(data)
        return FMOD_OK

    def fmod_seek(self, handle, pos, _userdata) -> int:
        try:
            self.seek_handle(handle, pos)
        except SoundPackError:
            return FMOD_ERR_FILE_BAD
        return FMOD_OK

    def attach(self, system: object) -> None:
        """Route this engine's file I/O through the pack. Blocking I/O
        configuration (pyfmodex set_file_system config #1): open/close/
        read/seek set, async pair null."""
        callbacks = (
            _FILE_OPEN_CALLBACK(self.fmod_open),
            _FILE_CLOSE_CALLBACK(self.fmod_close),
            _FILE_READ_CALLBACK(self.fmod_read),
            _FILE_SEEK_CALLBACK(self.fmod_seek),
        )

        # FMOD calls these long after this method returns.  Retain the ctypes
        # objects on the server and give pyfmodex their integer addresses so
        # its own temporary wrappers point at the retained trampolines.
        self._fmod_callbacks = callbacks
        callback_addresses = tuple(
            ctypes.cast(callback, ctypes.c_void_p).value for callback in callbacks
        )
        system.set_file_system(
            *callback_addresses,
            0,
            0,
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
