"""Sound-archive live update (Phase 6.4): the signed soundmanifest flow
-- download, checksum, validate the archive with the real SoundPack
reader BEFORE swapping, atomic replace, version stamp."""

import hashlib

import pytest

from iron_front.client.update import (
    ReleaseManifest,
    SoundPackUpdateConfig,
    run_sound_pack_update_flow,
)
from iron_front.common.soundpack import PackWriter, SoundPack

PACK_KEY = "test-pack-key-0123456789"


@pytest.fixture
def pack_dir(tmp_path):
    source = tmp_path / "sounds"
    (source / "weapons").mkdir(parents=True)
    (source / "ui").mkdir()
    (source / "weapons" / "p9_shot.wav").write_bytes(b"RIFF-fake-ogg-data")
    (source / "ui" / "menu_open.wav").write_bytes(b"RIFF-fake-ogg-data-2")
    return source


def make_pack(pack_dir, out):
    count = PackWriter(PACK_KEY).pack_directory(pack_dir, out)
    return out, count


def make_manifest(url, data, version="2.0.0"):
    return ReleaseManifest(
        version=version,
        url=url,
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        changelog="New sounds",
    )


def pack_config(host, tmp_path, signing_key, pack_path, version_url=True):
    return SoundPackUpdateConfig(
        base_url=host,
        pubkey_hex=signing_key.verify_key.encode().hex(),
        pack_path=pack_path,
        key=PACK_KEY,
    )


def test_enabled_requires_host_path_and_key(tmp_path):
    assert not SoundPackUpdateConfig().enabled
    assert not SoundPackUpdateConfig(base_url="http://x").enabled
    assert not SoundPackUpdateConfig(base_url="http://x", pack_path=tmp_path).enabled
    assert SoundPackUpdateConfig(
        base_url="http://x", pack_path=tmp_path / "sounds.dat", key="k"
    ).enabled


def test_from_env_reads_pack_settings(tmp_path):
    config = SoundPackUpdateConfig.from_env(
        {
            "IRON_FRONT_UPDATE_URL": "http://x",
            "IRON_FRONT_SOUNDS_DAT": str(tmp_path / "sounds.dat"),
            "IRON_FRONT_PACK_KEY": PACK_KEY,
        }
    )
    assert config.enabled
    assert config.pack_path == tmp_path / "sounds.dat"
    assert config.key == PACK_KEY
    assert config.local_version() == "0"  # no stamp yet


def test_stamp_roundtrip(tmp_path):
    config = SoundPackUpdateConfig(pack_path=tmp_path / "sounds.dat")
    config.write_stamp("1.2.3")
    assert config.local_version() == "1.2.3"
    assert config.stamp_path == tmp_path / "sounds.dat.version"


def test_flow_installs_validated_pack(tmp_path, host, signing_key, pack_dir):
    current = tmp_path / "sounds.dat"
    make_pack(pack_dir, current)
    (tmp_path / "sounds.dat.version").write_text("1.0.0\n")

    # the NEW pack: one extra sound
    (pack_dir / "ambience").mkdir()
    (pack_dir / "ambience" / "market.wav").write_bytes(b"RIFF-new")
    new_pack, count = make_pack(pack_dir, tmp_path / "_built.dat")
    assert count == 3

    url = f"{host}/sounds-new.dat"
    manifest = make_manifest(url, new_pack.read_bytes())
    from iron_front.client.update import manifest_to_json, sign_manifest

    data = manifest_to_json(manifest)
    (tmp_path / "soundmanifest.json").write_bytes(data)
    (tmp_path / "soundmanifest.json.sig").write_text(sign_manifest(data, "11" * 32))
    (tmp_path / "sounds-new.dat").write_bytes(new_pack.read_bytes())

    spoken: list[str] = []
    config = pack_config(host, tmp_path, signing_key, current)
    assert run_sound_pack_update_flow(config, spoken.append) is True
    assert config.local_version() == "2.0.0"
    # the swap really happened and the running game can open the result
    with SoundPack(current, PACK_KEY) as pack:
        assert len(pack) == 3
        assert pack.has("ambience/market.wav")
    assert not current.with_name("sounds.dat.new").exists()
    assert any("3 sounds" in line for line in spoken)


def test_flow_refuses_a_pack_that_the_key_cannot_open(tmp_path, host, signing_key, pack_dir):
    current = tmp_path / "sounds.dat"
    make_pack(pack_dir, current)
    before = current.read_bytes()

    # sealed with a DIFFERENT key -- checksum-valid, signature-valid, useless
    PackWriter("a-completely-different-key").pack_directory(pack_dir, tmp_path / "_built.dat")
    new_pack = tmp_path / "_built.dat"
    manifest = make_manifest(f"{host}/sounds-new.dat", new_pack.read_bytes())
    from iron_front.client.update import manifest_to_json, sign_manifest

    data = manifest_to_json(manifest)
    (tmp_path / "soundmanifest.json").write_bytes(data)
    (tmp_path / "soundmanifest.json.sig").write_text(sign_manifest(data, "11" * 32))
    (tmp_path / "sounds-new.dat").write_bytes(new_pack.read_bytes())

    spoken: list[str] = []
    assert run_sound_pack_update_flow(
        pack_config(host, tmp_path, signing_key, current), spoken.append
    ) is False
    assert current.read_bytes() == before  # old pack untouched
    assert any("unusable" in line for line in spoken)


def test_flow_refuses_checksum_mismatch(tmp_path, host, signing_key, pack_dir):
    current = tmp_path / "sounds.dat"
    make_pack(pack_dir, current)
    before = current.read_bytes()

    make_pack(pack_dir, tmp_path / "_built.dat")
    served = tmp_path / "sounds-new.dat"
    served.write_bytes(b"garbage-not-a-pack")
    manifest = make_manifest(f"{host}/sounds-new.dat", served.read_bytes(), version="2.0.0")
    # sign the REAL manifest but serve different bytes -> checksum catches it
    from iron_front.client.update import manifest_to_json, sign_manifest

    data = manifest_to_json(manifest)
    (tmp_path / "soundmanifest.json").write_bytes(data)
    (tmp_path / "soundmanifest.json.sig").write_text(sign_manifest(data, "11" * 32))

    spoken: list[str] = []
    assert run_sound_pack_update_flow(
        pack_config(host, tmp_path, signing_key, current), spoken.append
    ) is False
    assert current.read_bytes() == before
    assert any("checksum" in line.lower() for line in spoken)


def test_flow_noop_when_up_to_date(tmp_path, host, signing_key, pack_dir):
    current = tmp_path / "sounds.dat"
    make_pack(pack_dir, current)
    (tmp_path / "sounds.dat.version").write_text("9.9.9\n")
    make_pack(pack_dir, tmp_path / "_built.dat")
    manifest = make_manifest(f"{host}/sounds-new.dat", (tmp_path / "_built.dat").read_bytes(), version="1.0.0")
    from iron_front.client.update import manifest_to_json, sign_manifest

    data = manifest_to_json(manifest)
    (tmp_path / "soundmanifest.json").write_bytes(data)
    (tmp_path / "soundmanifest.json.sig").write_text(sign_manifest(data, "11" * 32))
    (tmp_path / "sounds-new.dat").write_bytes((tmp_path / "_built.dat").read_bytes())

    spoken: list[str] = []
    assert run_sound_pack_update_flow(
        pack_config(host, tmp_path, signing_key, current), spoken.append
    ) is False
    assert any("up to date" in line for line in spoken)


def test_flow_disabled_without_configuration(tmp_path):
    spoken: list[str] = []
    assert (
        run_sound_pack_update_flow(
            SoundPackUpdateConfig(base_url="", pack_path=tmp_path / "s.dat", key="k"),
            spoken.append,
        )
        is False
    )
    assert spoken == []


def test_first_install_when_no_stamp(tmp_path, host, signing_key, pack_dir):
    """No pack + no stamp = version 0: any manifest version installs."""
    current = tmp_path / "sounds.dat"
    make_pack(pack_dir, tmp_path / "_built.dat")
    from iron_front.client.update import manifest_to_json, sign_manifest

    manifest = make_manifest(f"{host}/sounds-new.dat", (tmp_path / "_built.dat").read_bytes(), version="0.0.1")
    data = manifest_to_json(manifest)
    (tmp_path / "soundmanifest.json").write_bytes(data)
    (tmp_path / "soundmanifest.json.sig").write_text(sign_manifest(data, "11" * 32))
    (tmp_path / "sounds-new.dat").write_bytes((tmp_path / "_built.dat").read_bytes())

    spoken: list[str] = []
    assert run_sound_pack_update_flow(
        pack_config(host, tmp_path, signing_key, current), spoken.append
    ) is True
    assert SoundPack(current, PACK_KEY).has("weapons/p9_shot.wav")
