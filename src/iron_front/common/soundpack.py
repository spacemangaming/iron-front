"""The sealed sound archive (Phase 2.7, README §7a): one `.dat` container
holding the whole asset library, read back through random-access
decryption -- the client plays from it directly and never unpacks it to
disk.

Container layout (`IFP1`, little-endian throughout)::

    offset 0   4s   magic b"IFP1"
    offset 4   u32  flags (bit 0 set = payload encrypted)
    offset 8   16s  salt (random per archive)
    offset 24  u64  key check (first 8 bytes of sha256(key || salt))
    offset 32  u32  entry count
    offset 36  ...  payload: entry index first, then every body

Everything from offset 36 on is one encrypted stream. The index sits at
the head of that stream so file *names* don't leak either -- an archive
with a plaintext index would advertise its own table of contents.

Encryption is a keyed XOR keystream (decision recorded in
IMPLEMENTATION_PLAN.md §6): keystream block `i` is sha256(key || salt ||
u64(i)), and the block for any payload byte is derivable from that
byte's offset alone. Random access is the whole design constraint -- the
FMOD read path wants small reads mid-file, per playing sound, and a
sequential cipher would force decrypting everything before each read.
AES was rejected on shape, not strength: these are game sounds we own,
so the goal is keeping the library casually unextractable and its
distribution single-file, not defeating a determined cryptanalyst. Each
entry carries a crc32 of its plaintext, which is what actually catches a
corrupted archive, a truncated download, or a wrong key that got past
the header check.

Donor: ZHA's utils/pack_file.py (SFPv) + pack_sounds.py, both rewritten:
the SFPv index was unencrypted, its per-file headers sat in the plain
body region, and its key was hardcoded in the packing script -- the
exact pattern behind the leaked-key risk in IMPLEMENTATION_PLAN.md §7.
The key here always comes from the caller (env / CLI flag), never the
source tree.
"""
from __future__ import annotations

import hashlib
import os
import struct
import zlib
from pathlib import Path
from typing import Self

MAGIC = b"IFP1"
FLAG_ENCRYPTED = 0x1
"""No encrypted=False path is produced by the tools (an unsealed library
is exactly what this format exists to avoid) -- the flag exists so a
future plaintext variant of the container can be read by the same
parser instead of needing a second one."""

_HEADER = struct.Struct("<4sI16sQI")
HEADER_SIZE = _HEADER.size  # 36: magic, flags, salt, key check, count

_NAME_LEN = struct.Struct("<H")
_ENTRY_META = struct.Struct("<QQI")  # body offset (payload-relative), length, crc32

KEY_CHECK_BYTES = 8
_CHUNK = 1 << 20  # body streaming chunk for the writer
_HASH = 32

DEFAULT_PACK_PATH_ENV = "IRON_FRONT_SOUNDS_DAT"
DEFAULT_KEY_ENV = "IRON_FRONT_PACK_KEY"
PACK_URI_PREFIX = "ifp://"
"""How a packed file is addressed once the archive is attached to the
audio engine: create_sound(PACK_URI_PREFIX + name) is routed to the pack
by the client's file callbacks (client/audio/pack_file_system.py) and
never touches the filesystem."""


class SoundPackError(Exception):
    """An archive can't be opened or read -- bad magic, wrong key,
    truncated index, or a body failing its integrity check."""


def _mask(key: bytes, salt: bytes, position: int, length: int) -> bytes:
    """Keystream for payload bytes [position, position + length): the
    concatenated sha256 blocks covering that range, sliced to it. Cost is
    ceil(length/32) hashes starting from whichever block the range begins
    in -- independent of how deep into the archive the read sits."""
    if position < 0 or length < 0:
        raise SoundPackError("negative keystream range")
    first, last = position // _HASH, max(position + length - 1, 0) // _HASH
    parts = [
        hashlib.sha256(key + salt + struct.pack("<Q", index)).digest()
        for index in range(first, last + 1)
    ]
    start = position % _HASH
    return b"".join(parts)[start : start + length]


def _crypt(key: bytes, salt: bytes, data: bytes, position: int) -> bytes:
    """XOR `data` with the keystream at payload offset `position` (the
    transform is its own inverse)."""
    mask = _mask(key, salt, position, len(data))
    return bytes(a ^ b for a, b in zip(data, mask))


def key_check_value(key: bytes | str, salt: bytes) -> int:
    """The header's stored key check -- enough to say "wrong key" with
    certainty the player will never hit by accident, without storing
    anything that helps recover the key."""
    if isinstance(key, str):
        key = key.encode("utf-8")
    return struct.unpack("<Q", hashlib.sha256(key + salt).digest()[:KEY_CHECK_BYTES])[0]


class _PayloadReader:
    """Sequential decrypted reads from the payload, for index parsing --
    grows a decrypted buffer on demand so the index never has to be
    sized up front."""

    def __init__(self, fileobj, key: bytes, salt: bytes) -> None:
        self._file = fileobj
        self._key = key
        self._salt = salt
        self._position = 0  # payload-relative
        self._buffer = b""

    def read(self, count: int) -> bytes:
        while len(self._buffer) < count:
            chunk = self._file.read(max(count - len(self._buffer), 4096))
            if not chunk:
                raise SoundPackError("archive truncated inside the encrypted payload")
            self._buffer += _crypt(self._key, self._salt, chunk, self._position)
            self._position += len(chunk)
        out, self._buffer = self._buffer[:count], self._buffer[count:]
        return out


class SoundPack:
    """An opened, read-only archive. Holds the parsed index plus the open
    file handle; `read()` returns decrypted, crc-verified bytes."""

    def __init__(self, path: str | Path, key: bytes | str) -> None:
        if isinstance(key, str):
            key = key.encode("utf-8")
        if not key:
            raise SoundPackError("an empty key can't open an encrypted archive")
        self.path = Path(path)
        self._key = key
        self._file = open(self.path, "rb")  # noqa: SIM115 -- closed in close()
        try:
            header = self._file.read(HEADER_SIZE)
            if len(header) < HEADER_SIZE:
                raise SoundPackError(f"{self.path}: truncated header")
            magic, flags, salt, stored_check, count = _HEADER.unpack(header)
            if magic != MAGIC:
                raise SoundPackError(f"{self.path}: not an IFP1 archive")
            self.flags = flags
            self.salt = salt
            self._encrypted = bool(flags & FLAG_ENCRYPTED)
            if self._encrypted and stored_check != key_check_value(key, salt):
                raise SoundPackError(f"{self.path}: wrong key")

            self._entries: dict[str, tuple[int, int, int]] = {}
            reader = _PayloadReader(self._file, key, salt) if self._encrypted else _PlainReader(self._file)
            for _ in range(count):
                (name_len,) = _NAME_LEN.unpack(reader.read(_NAME_LEN.size))
                name = reader.read(name_len).decode("utf-8")
                offset, length, crc = _ENTRY_META.unpack(reader.read(_ENTRY_META.size))
                self._entries[name] = (offset, length, crc)
        except SoundPackError:
            self._file.close()
            raise
        except Exception as exc:
            self._file.close()
            raise SoundPackError(f"{self.path}: unreadable ({exc})") from exc

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def close(self) -> None:
        self._file.close()

    def __len__(self) -> int:
        return len(self._entries)

    def names(self) -> list[str]:
        return sorted(self._entries)

    def has(self, name: str) -> bool:
        return name in self._entries

    def entry_names_like(self, suffix: str) -> list[str]:
        """Every stored name ending in `suffix` (e.g. ".ogg") -- used by
        the validator to check mappings against the archive without
        knowing each entry's extension convention."""
        return sorted(name for name in self._entries if name.endswith(suffix))

    def read(self, name: str) -> bytes:
        """Decrypted, crc-verified body of `name`. Raises SoundPackError
        for an unknown name or a failed integrity check -- callers turn
        that into "sound missing" logs, not crashes."""
        entry = self._entries.get(name)
        if entry is None:
            raise SoundPackError(f"{self.path}: no entry named {name!r}")
        offset, length, crc = entry
        payload_position = offset  # index size is implicit in stored offsets
        self._file.seek(HEADER_SIZE + payload_position)
        raw = self._file.read(length)
        if len(raw) < length:
            raise SoundPackError(f"{self.path}: {name!r} is truncated")
        body = _crypt(self._key, self.salt, raw, payload_position) if self._encrypted else raw
        actual_crc = zlib.crc32(body)
        if actual_crc != crc:
            raise SoundPackError(f"{self.path}: {name!r} failed its integrity check")
        return body

    def size(self, name: str) -> int:
        entry = self._entries.get(name)
        if entry is None:
            raise SoundPackError(f"{self.path}: no entry named {name!r}")
        return entry[1]

    def open_stream(self, name: str) -> PackFileStream:
        """An in-memory read/seek view of one entry -- the shape the
        FMOD file callbacks need (open -> seek/read -> close). The entry
        is decrypted once, whole, at open: single entries are SFX-sized
        (largest in the library is a few MB) and the engine's sound cache
        opens each name once, so the transient copy is cheaper than
        servicing callbacks straight off the encrypted file."""
        return PackFileStream(name, self.read(name))


class PackFileStream:
    """A decrypted entry served as a positioned byte source."""

    def __init__(self, name: str, data: bytes) -> None:
        self.name = name
        self._data = data
        self._position = 0

    @property
    def size(self) -> int:
        return len(self._data)

    def read(self, count: int) -> bytes:
        out = self._data[self._position : self._position + count]
        self._position += len(out)
        return out

    def seek(self, position: int) -> None:
        self._position = max(0, min(position, len(self._data)))


class _PlainReader:
    """The unencrypted-payload twin of _PayloadReader (kept so the parser
    has exactly one code path regardless of the flag)."""

    def __init__(self, fileobj) -> None:
        self._file = fileobj

    def read(self, count: int) -> bytes:
        data = self._file.read(count)
        if len(data) < count:
            raise SoundPackError("archive truncated inside the payload")
        return data


class PackWriter:
    """Builds an archive from a directory. Streams bodies chunkwise --
    the library is on the order of a gigabyte and must not be held in
    RAM -- but buffers the index, which is tiny and must precede them."""

    def __init__(self, key: bytes | str, salt: bytes | None = None) -> None:
        if isinstance(key, str):
            key = key.encode("utf-8")
        if not key:
            raise SoundPackError("refusing to pack with an empty key")
        self._key = key
        self._salt = salt if salt is not None else os.urandom(16)

    def pack_directory(self, source_dir: str | Path, out_path: str | Path) -> int:
        """Write `source_dir`'s files (recursively, internal names are
        slash-separated relative paths) to `out_path`. Returns the entry
        count. Deterministic ordering (sorted names) so repacking the
        same tree yields a comparable archive."""
        source = Path(source_dir)
        files = sorted(path for path in source.rglob("*") if path.is_file())
        if not files:
            raise SoundPackError(f"{source}: no files to pack")
        names = [path.relative_to(source).as_posix() for path in files]
        metadata: list[tuple[int, int]] = []
        for path in files:
            crc = 0
            with path.open("rb") as source_file:
                while chunk := source_file.read(_CHUNK):
                    crc = zlib.crc32(chunk, crc)
            metadata.append((path.stat().st_size, crc))

        # Index first: sizes don't depend on bodies, so body offsets are
        # computable up front.
        index_size = sum(
            _NAME_LEN.size + len(name.encode("utf-8")) + _ENTRY_META.size for name in names
        )
        offset = index_size
        entries = []
        for name, (length, crc) in zip(names, metadata):
            entries.append((name, offset, length, crc))
            offset += length

        with open(out_path, "wb") as out:
            out.write(
                _HEADER.pack(
                    MAGIC,
                    FLAG_ENCRYPTED,
                    self._salt,
                    key_check_value(self._key, self._salt),
                    len(entries),
                )
            )
            index = b""
            for name, entry_offset, length, crc in entries:
                encoded = name.encode("utf-8")
                index += _NAME_LEN.pack(len(encoded)) + encoded + _ENTRY_META.pack(
                    entry_offset, length, crc
                )
            out.write(_crypt(self._key, self._salt, index, 0))
            payload_position = index_size
            for path in files:
                with path.open("rb") as source_file:
                    chunk = source_file.read(_CHUNK)
                    while chunk:
                        out.write(_crypt(self._key, self._salt, chunk, payload_position))
                        payload_position += len(chunk)
                        chunk = source_file.read(_CHUNK)
        return len(entries)


def open_from_env(
    path_env: str = DEFAULT_PACK_PATH_ENV, key_env: str = DEFAULT_KEY_ENV
) -> SoundPack | None:
    """Open the archive named by the environment, or None when either
    variable is unset / the file is missing -- and None (not a crash) on
    a bad key or corrupt archive, so a client can always fall back to the
    raw sounds/ directory. A *successful* open is the loud path: the
    caller logs which source it's playing from."""
    path = os.environ.get(path_env)
    key = os.environ.get(key_env)
    if not path or not key or not Path(path).is_file():
        return None
    try:
        return SoundPack(path, key)
    except SoundPackError:
        return None
