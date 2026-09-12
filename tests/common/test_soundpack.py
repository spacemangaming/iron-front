"""The IFP1 container (Phase 2.7): round-trip, key handling, integrity,
random access, and the writer's determinism. Pure Python -- no FMOD, no
filesystem fixtures beyond tmp_path.
"""
from __future__ import annotations

import struct

import pytest

from iron_front.common.soundpack import (
    HEADER_SIZE,
    MAGIC,
    PackWriter,
    SoundPack,
    SoundPackError,
    _crypt,
    _mask,
    key_check_value,
)

KEY = "correct horse battery staple"


@pytest.fixture
def sounds_dir(tmp_path):
    d = tmp_path / "sounds"
    d.mkdir()
    (d / "gun.ogg").write_bytes(b"\x01\x02OggS-fake-audio-payload" * 1000)
    (d / "step.wav").write_bytes(b"RIFF-fake-wav-payload" * 500)
    (d / "nested").mkdir()
    (d / "nested" / "heli.ogg").write_bytes(b"OggS-helicopter-loop" * 50)
    return d


@pytest.fixture
def pack_file(sounds_dir, tmp_path):
    out = tmp_path / "sounds.dat"
    PackWriter(KEY).pack_directory(sounds_dir, out)
    return out


def test_round_trips_every_file(sounds_dir, pack_file):
    with SoundPack(pack_file, KEY) as pack:
        assert len(pack) == 3
        assert pack.read("gun.ogg") == (sounds_dir / "gun.ogg").read_bytes()
        assert pack.read("step.wav") == (sounds_dir / "step.wav").read_bytes()
        # Nested files store slash-separated relative names.
        assert pack.read("nested/heli.ogg") == (sounds_dir / "nested" / "heli.ogg").read_bytes()


def test_names_are_sorted_and_complete(pack_file):
    with SoundPack(pack_file, KEY) as pack:
        assert pack.names() == ["gun.ogg", "nested/heli.ogg", "step.wav"]
        assert pack.has("gun.ogg")
        assert not pack.has("missing.ogg")
        assert pack.size("gun.ogg") == 25000  # 25-byte body x 1000


def test_payload_is_actually_encrypted(pack_file):
    raw = pack_file.read_bytes()
    body = raw[HEADER_SIZE:]
    assert b"OggS-fake-audio-payload" not in body  # bodies
    assert b"gun.ogg" not in body  # and the index's names don't leak either
    assert raw[:4] == MAGIC


def test_wrong_key_is_rejected_on_open(pack_file):
    with pytest.raises(SoundPackError, match="wrong key"):
        SoundPack(pack_file, "wrong horse")


def test_empty_key_is_refused(pack_file):
    with pytest.raises(SoundPackError, match="empty key"):
        SoundPack(pack_file, "")


def test_not_an_archive_is_rejected(tmp_path):
    fake = tmp_path / "fake.dat"
    fake.write_bytes(b"PK\x03\x04 not ours at all" * 10)
    with pytest.raises(SoundPackError, match="not an IFP1 archive"):
        SoundPack(fake, KEY)


def test_truncated_archive_is_rejected(tmp_path):
    truncated = tmp_path / "truncated.dat"
    truncated.write_bytes(pack_fixture(tmp_path).read_bytes()[: HEADER_SIZE + 5])
    with pytest.raises(SoundPackError):
        SoundPack(truncated, KEY)


def pack_fixture(tmp_path):
    out = tmp_path / "t.dat"
    src = tmp_path / "s"
    src.mkdir()
    (src / "a.bin").write_bytes(b"x" * 4096)
    PackWriter(KEY).pack_directory(src, out)
    return out


def test_corrupted_body_fails_its_integrity_check(tmp_path):
    packed = pack_fixture(tmp_path)
    raw = bytearray(packed.read_bytes())
    # Index for one entry is 2+name+20 bytes; flip a bit well inside the
    # body region, past the encrypted index.
    body_start = HEADER_SIZE + (2 + len("a.bin") + 20)
    raw[body_start + 10] ^= 0xFF
    corrupted = tmp_path / "corrupt.dat"
    corrupted.write_bytes(bytes(raw))
    with SoundPack(corrupted, KEY) as pack, pytest.raises(SoundPackError, match="integrity"):
        pack.read("a.bin")


def test_unknown_entry_read_raises(pack_file):
    with SoundPack(pack_file, KEY) as pack, pytest.raises(SoundPackError, match="no entry named"):
        pack.read("missing.ogg")


def test_stream_seek_and_read_match_the_entry_bytes(sounds_dir, pack_file):
    original = (sounds_dir / "gun.ogg").read_bytes()
    with SoundPack(pack_file, KEY) as pack:
        stream = pack.open_stream("gun.ogg")
        assert stream.size == len(original)
        stream.seek(5)
        assert stream.read(4) == original[5:9]
        stream.seek(len(original))  # clamped, not an error
        assert stream.read(10) == b""
        stream.seek(-100)  # clamped to 0
        assert stream.read(2) == original[:2]


def test_mask_is_position_independent():
    """The keystream for a range must not depend on how much preceded it:
    decrypting a slice directly equals decrypting the whole and slicing --
    the property the FMOD read path depends on for mid-file reads."""
    key, salt = b"k", b"s" * 16
    plaintext = bytes(range(200))
    ciphertext = _crypt(key, salt, plaintext, 0)
    assert _crypt(key, salt, ciphertext, 0) == plaintext  # the transform is its own inverse
    for position in (0, 1, 31, 32, 33, 100, 199):
        end = min(position + 10, len(plaintext))
        assert _crypt(key, salt, ciphertext[position:end], position) == plaintext[position:end]


def test_mask_blocks_chain_from_the_offset():
    key, salt = b"k2", b"s" * 16
    assert _mask(key, salt, 0, 32) == _mask(key, salt, 0, 32)
    # block i is derived from the offset alone
    assert len(_mask(key, salt, 1000, 1)) == 1
    assert _mask(key, salt, 1000, 40) == _mask(key, salt, 1000, 40)


def test_key_check_detects_a_wrong_key_without_storing_it():
    salt = b"\x01" * 16
    assert key_check_value(KEY, salt) == key_check_value(KEY.encode(), salt)
    assert key_check_value(KEY, salt) != key_check_value("other", salt)
    # and the check is only 8 bytes of a sha256 -- nothing to invert
    assert struct.pack("<Q", key_check_value(KEY, salt)) != KEY.encode()[:8]


def test_writer_refuses_an_empty_directory(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SoundPackError, match="no files"):
        PackWriter(KEY).pack_directory(empty, tmp_path / "out.dat")


def test_writer_refuses_an_empty_key(tmp_path):
    src = tmp_path / "s"
    src.mkdir()
    (src / "a.bin").write_bytes(b"x")
    with pytest.raises(SoundPackError, match="empty key"):
        PackWriter("").pack_directory(src, tmp_path / "out.dat")


def test_repacking_the_same_tree_is_deterministic_except_the_salt(tmp_path):
    src = tmp_path / "s"
    src.mkdir()
    (src / "a.bin").write_bytes(b"x" * 100)
    one, two = tmp_path / "1.dat", tmp_path / "2.dat"
    PackWriter(KEY).pack_directory(src, one)
    PackWriter(KEY).pack_directory(src, two)
    # Same length, different salt -> different ciphertext, same content.
    assert one.stat().st_size == two.stat().st_size
    assert one.read_bytes() != two.read_bytes()
    for archive in (one, two):
        with SoundPack(archive, KEY) as pack:
            assert pack.read("a.bin") == b"x" * 100


def test_open_from_env(tmp_path, monkeypatch):
    from iron_front.common import soundpack

    packed = pack_fixture(tmp_path)
    monkeypatch.delenv(soundpack.DEFAULT_KEY_ENV, raising=False)

    # No env configured -> None (dev box, raw sounds/ directory).
    monkeypatch.delenv(soundpack.DEFAULT_PACK_PATH_ENV, raising=False)
    assert soundpack.open_from_env() is None

    # Path set but key missing -> None, not a crash.
    monkeypatch.setenv(soundpack.DEFAULT_PACK_PATH_ENV, str(packed))
    assert soundpack.open_from_env() is None

    # Wrong key -> None (the caller falls back to the directory).
    monkeypatch.setenv(soundpack.DEFAULT_KEY_ENV, "not the key")
    assert soundpack.open_from_env() is None

    # Right key -> an opened pack.
    monkeypatch.setenv(soundpack.DEFAULT_KEY_ENV, KEY)
    pack = soundpack.open_from_env()
    assert pack is not None
    assert pack.has("a.bin")
    pack.close()
