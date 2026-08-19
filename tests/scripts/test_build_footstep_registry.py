from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "build_footstep_registry.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("build_footstep_registry", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def module():
    return _load_module()


def test_groups_step_variants_into_a_family(tmp_path, module):
    for name in ("grass2step1.ogg", "grass2step2.ogg", "grass2step3.ogg"):
        (tmp_path / name).touch()
    registry = module.build_registry(tmp_path)
    assert set(registry["grass"]) == {"grass2step1.ogg", "grass2step2.ogg", "grass2step3.ogg"}


def test_family_without_a_leading_digit(tmp_path, module):
    (tmp_path / "appartmentstep1.ogg").touch()
    registry = module.build_registry(tmp_path)
    assert registry["appartment"] == ["appartmentstep1.ogg"]


def test_two_digit_surface_id_still_groups_by_base_name(tmp_path, module):
    for name in ("concrete14step1.ogg", "concrete24step1.ogg"):
        (tmp_path / name).touch()
    registry = module.build_registry(tmp_path)
    assert set(registry["concrete"]) == {"concrete14step1.ogg", "concrete24step1.ogg"}


def test_non_footstep_files_are_ignored(tmp_path, module):
    (tmp_path / "weapon_fire.ogg").touch()
    (tmp_path / "grass2step1.ogg").touch()
    registry = module.build_registry(tmp_path)
    assert list(registry.keys()) == ["grass"]


def test_missing_directory_returns_empty_registry(module):
    registry = module.build_registry(Path("/nonexistent/path/xyz"))
    assert registry == {}


def test_registry_is_sorted(tmp_path, module):
    (tmp_path / "wood2step1.ogg").touch()
    (tmp_path / "grass2step1.ogg").touch()
    registry = module.build_registry(tmp_path)
    assert list(registry.keys()) == ["grass", "wood"]
