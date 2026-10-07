"""Build pipeline (Phase 7): the orchestration is what can break
silently -- wrong entry point, data files that don't ride along,
signing invoked without a seed. The tool's real work runs on a build
box with Nuitka; here we verify the plan it prints and the staging it
does, entirely in tmp dirs."""
from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

TOOLS = pathlib.Path(__file__).resolve().parents[2] / "tools" / "build_client.py"
spec = importlib.util.spec_from_file_location("build_client", TOOLS)
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def test_commands_target_the_real_entry_and_ride_along_data(tmp_path):
    stage = tmp_path / "stage"
    stage.mkdir()
    cmd = build.nuitka_command(stage, ["--lto=no"])
    assert cmd[-1] == str(build.ENTRY)
    assert "--onefile" in cmd
    assert [part for part in cmd if part.startswith("--include-package=")] == [
        "--include-package=prism"
    ]
    assert f"--output-dir={stage}" in cmd
    assert "--output-filename=iron-front-client.exe" in cmd
    assert "--include-package=prism" in cmd
    assert f"--user-package-configuration-file={build.NUITKA_PACKAGE_CONFIG}" in cmd
    assert f"--include-data-dir={build.CONTENT_DIR}=share/iron-front/content" in cmd
    # sounds.dat stays external so it can update independently.
    assert not any("sounds.dat" in part for part in cmd)
    (stage / "sounds.dat").write_bytes(b"x")
    cmd = build.nuitka_command(stage, [])
    assert not any("sounds.dat" in part for part in cmd)

    sign = build.sign_command(stage, "1.2.3", None)
    assert any("publish_release.py" in part for part in sign)
    assert "1.2.3" in sign


def test_prism_native_backend_is_declared_for_nuitka():
    config = build.NUITKA_PACKAGE_CONFIG.read_text(encoding="utf-8")

    assert '"site-packages/prism/_native"' in config
    assert '"prism._prism_cffi"' in config
    assert 'dest_path: "prism/_native"' in config


def test_dry_run_executes_nothing_but_prints_the_plan(capsys, monkeypatch):
    def no_run(*_a, **_k):  # pragma: no cover
        pytest.fail("subprocess ran during --dry-run")

    monkeypatch.setattr(build.subprocess, "run", no_run)
    argv = sys.argv
    sys.argv = ["build_client.py", "--dry-run", "--stage", "/tmp/unused-stage"]
    try:
        rc = build.main()
    finally:
        sys.argv = argv
    assert rc == 0
    out = capsys.readouterr().out
    assert "[validate]" in out and "[pack]" in out and "[compile]" in out
    assert str(build.ENTRY) in out


def test_staging_copies_runtime_files_without_loose_content(tmp_path):
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "iron-front-client.bin").write_bytes(b"binary")
    sounds = tmp_path / "packed.dat"
    sounds.write_bytes(b"SOUND")
    loose_content = stage / "content"
    loose_content.mkdir()
    (loose_content / "weapons.json").write_text("do not ship", encoding="utf-8")
    staged = build.stage_artifacts(stage, sounds, pack_key="test-pack-key-123")
    names = {p.name for p in staged}
    assert "sounds.dat" in names and "iron-front-client.bin" in names
    assert "content" not in names
    assert not loose_content.exists()
    assert (stage / "sounds.dat").read_bytes() == b"SOUND"
    assert (stage / "sound-pack.key").read_text(encoding="utf-8") == "test-pack-key-123"


def test_staging_sound_pack_in_place(tmp_path):
    stage = tmp_path / "stage"
    stage.mkdir()
    sounds = stage / "sounds.dat"
    sounds.write_bytes(b"SOUND")

    build.stage_artifacts(stage, sounds, pack_key="test-pack-key-456")

    assert sounds.read_bytes() == b"SOUND"


def test_sign_refuses_without_a_seed(monkeypatch, tmp_path):
    monkeypatch.delenv(build.SEED_ENV, raising=False)
    argv = sys.argv
    sys.argv = ["build_client.py", "--stage", str(tmp_path / "s"), "--sign",
                "--skip-validate", "--skip-sounds", "--skip-compile"]
    try:
        with pytest.raises(SystemExit, match="sign needs"):
            build.main()
    finally:
        sys.argv = argv
