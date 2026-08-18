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

THIRD_PARTY_DIR = Path(__file__).resolve().parent / "third_party"


def bootstrap() -> None:
    if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
        os.add_dll_directory(str(THIRD_PARTY_DIR))
