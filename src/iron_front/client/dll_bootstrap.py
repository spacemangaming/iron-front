"""Windows DLL search-path bootstrap (Phase 0.4).

Python 3.8+ on Windows stops searching the current working directory (or
even the importing module's directory) for DLLs loaded via ctypes.CDLL --
must register the directory explicitly before any ctypes import that
depends on a vendored DLL (fmod.dll, SRAL.dll, nvdaControllerClient.dll).
Call this once, first thing, at client entry point.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

THIRD_PARTY_DIR = Path(__file__).resolve().parent / "third_party"
_DLL_DIRECTORY_HANDLES: list[tuple[Path, Any]] = []


def candidate_directories() -> tuple[Path, ...]:
    """Possible DLL locations in source, Nuitka, and installed builds."""
    candidates = (
        Path(sys.argv[0]).resolve().parent / "third_party",
        THIRD_PARTY_DIR,
        Path(__file__).resolve().parents[2] / "third_party",
    )
    return tuple(dict.fromkeys(path for path in candidates if path.is_dir()))


def bootstrap() -> tuple[Path, ...]:
    """Register every real bundled DLL directory for this process.

    Keep the objects returned by ``add_dll_directory`` alive: closing or
    collecting one removes that directory from Windows' DLL search path.
    """
    directories = candidate_directories()
    if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
        registered = {str(path) for path, _handle in _DLL_DIRECTORY_HANDLES}
        for directory in directories:
            if str(directory) not in registered:
                handle = os.add_dll_directory(str(directory))
                _DLL_DIRECTORY_HANDLES.append((directory, handle))
    return directories
