from __future__ import annotations

from pathlib import Path

from iron_front.client import dll_bootstrap


def test_installed_third_party_directory_is_discovered(monkeypatch, tmp_path: Path) -> None:
    executable = tmp_path / "iron-front-client.exe"
    installed_dlls = tmp_path / "third_party"
    installed_dlls.mkdir()
    monkeypatch.setattr(dll_bootstrap.sys, "argv", [str(executable)])

    assert installed_dlls in dll_bootstrap.candidate_directories()


def test_missing_candidate_directories_are_not_returned(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(dll_bootstrap.sys, "argv", [str(tmp_path / "missing.exe")])
    monkeypatch.setattr(dll_bootstrap, "THIRD_PARTY_DIR", tmp_path / "missing-module-dir")
    monkeypatch.setattr(dll_bootstrap, "__file__", str(tmp_path / "pkg" / "client" / "boot.py"))

    assert dll_bootstrap.candidate_directories() == ()


def test_bootstrap_keeps_dll_directory_handle_alive(monkeypatch, tmp_path: Path) -> None:
    dll_dir = tmp_path / "third_party"
    dll_dir.mkdir()
    handle = object()
    calls: list[str] = []
    monkeypatch.setattr(dll_bootstrap.sys, "platform", "win32")
    monkeypatch.setattr(dll_bootstrap, "candidate_directories", lambda: (dll_dir,))
    monkeypatch.setattr(
        dll_bootstrap.os,
        "add_dll_directory",
        lambda path: calls.append(path) or handle,
        raising=False,
    )
    dll_bootstrap._DLL_DIRECTORY_HANDLES.clear()

    assert dll_bootstrap.bootstrap() == (dll_dir,)
    assert dll_bootstrap.bootstrap() == (dll_dir,)
    assert calls == [str(dll_dir)]
    assert dll_bootstrap._DLL_DIRECTORY_HANDLES == [(dll_dir, handle)]
