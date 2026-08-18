"""Iron Front client entry point. Launches the wx main menu (Phase 1.9) --
no connection is made until the player picks Log In or Register there.

Windows only (wx/FMOD are Windows DLLs -- see client/third_party/). For a
no-UI debug/dev tool that connects immediately (handy on Linux, where wx
isn't installed), see client/debug_stub.py instead.
"""
from __future__ import annotations

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="Iron Front client")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    from iron_front.client.ui.shell import main as shell_main

    shell_main(args.host, args.port)


if __name__ == "__main__":
    main()
