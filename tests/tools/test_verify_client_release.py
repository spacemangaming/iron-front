"""Release auditing must fail closed on private loose content."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "tools" / "verify_client_release.py"
spec = importlib.util.spec_from_file_location("verify_client_release", TOOL)
verify_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify_release)


def test_loose_content_directory_is_rejected_before_other_checks(tmp_path: Path) -> None:
    (tmp_path / "content").mkdir()

    with pytest.raises(SystemExit, match="loose content directory must never ship"):
        verify_release.verify(tmp_path)
