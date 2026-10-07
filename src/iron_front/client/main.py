"""Iron Front client entry point. Launches the wx main menu (Phase 1.9) --
no connection is made until the player picks Log In or Register there.

Windows only (wx/FMOD are Windows DLLs -- see client/third_party/). For a
no-UI debug/dev tool that connects immediately (handy on Linux, where wx
isn't installed), see client/debug_stub.py instead.
"""
from __future__ import annotations

import argparse
import os
import sys
import traceback
from pathlib import Path

GAME_NAME = os.environ.get("IRON_FRONT_GAME_NAME", "Iron Front")
"""Shown on the main menu window/title and spoken in its opening
announcement -- override for a reskin/whitelabel build without touching
shell.py itself."""

NET_ADDRESS = os.environ.get("IRON_FRONT_NET_ADDRESS", "spacemangaming.vineyard.haus")
NET_PORT = int(os.environ.get("IRON_FRONT_NET_PORT", "5029"))
"""What the client connects to by default -- a `--host`/`--port` flag on
the command line still overrides these, same as before."""


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{GAME_NAME} client")
    parser.add_argument("--host", default=NET_ADDRESS)
    parser.add_argument("--port", type=int, default=NET_PORT)
    parser.add_argument(
        "--auto-login",
        action="store_true",
        help="Attempt auto-login immediately on launch instead of waiting for Log In button",
    )
    parser.add_argument(
        "--no-auto-login",
        action="store_true",
        help="Skip auto-login and open login prompt when Log In is pressed",
    )
    parser.add_argument(
        "--set-account",
        action="store_true",
        help="Configure saved credentials and auto-login setting without logging in or registering",
    )
    parser.add_argument(
        "--startup-check",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    args = parser.parse_args()

    _configure_bundled_sound_pack()
    if args.startup_check:
        _startup_check()
        return
    _maybe_update()
    _attribution_splash()

    from iron_front.client.ui.shell import main as shell_main

    shell_main(
        args.host,
        args.port,
        game_name=GAME_NAME,
        allow_auto_login=not args.no_auto_login,
        startup_auto_login=args.auto_login and not args.no_auto_login,
        open_set_account=args.set_account,
    )


def _startup_check() -> None:
    """Exercise installed runtime dependencies without entering a UI loop."""
    from iron_front.client.dll_bootstrap import bootstrap

    dll_dirs = bootstrap()
    if not dll_dirs:
        raise RuntimeError("no bundled third_party DLL directory found")

    from iron_front.client.audio.engine import FMOD_AVAILABLE
    from iron_front.client.ui import shell
    from iron_front.common.paths import DEFAULT_CONTENT_DIR
    from iron_front.server.content.loader import ContentRegistry

    if not shell.WX_AVAILABLE:
        raise RuntimeError("wxPython is unavailable in the packaged client")
    if not FMOD_AVAILABLE:
        raise RuntimeError("FMOD is unavailable in the packaged client")
    content = ContentRegistry.load(DEFAULT_CONTENT_DIR)
    if not content.map_paths:
        raise RuntimeError(f"packaged content has no maps at {DEFAULT_CONTENT_DIR}")


def _write_crash_log() -> Path | None:
    """Persist otherwise-invisible failures from the windowed executable."""
    override = os.environ.get("IRON_FRONT_CRASH_LOG", "").strip()
    if override:
        path = Path(override)
    else:
        root = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        path = root / "IronFront" / "crash.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(traceback.format_exc(), encoding="utf-8")
    except OSError:
        return None
    return path


def _configure_bundled_sound_pack() -> None:
    """Use the release's external sound archive without manual setup."""
    release_dir = Path(sys.argv[0]).resolve().parent
    pack_path = release_dir / "sounds.dat"
    key_path = release_dir / "sound-pack.key"
    if not pack_path.is_file() or not key_path.is_file():
        return
    try:
        key = key_path.read_text(encoding="utf-8").strip()
    except OSError:
        return
    if key:
        os.environ.setdefault("IRON_FRONT_SOUNDS_DAT", str(pack_path))
        os.environ.setdefault("IRON_FRONT_PACK_KEY", key)


def _attribution_splash() -> None:
    """FMOD's license wants attribution in the product (plan Phase 7);
    in an audio-first game the honest place is the speakers: spoken once
    before the menu, with a text fallback when there's no TTS. Skippable
    for dev runs via IRON_FRONT_NO_SPLASH."""
    if os.environ.get("IRON_FRONT_NO_SPLASH"):
        return
    line = f"{GAME_NAME}. Sound engine: FMOD Studio, by Firelight Technologies."
    try:
        from iron_front.client.speech.tts import Priority, SpeechEngine

        SpeechEngine().output(line, priority=Priority.NORMAL)
    except Exception:  # noqa: BLE001 -- attribution must never block launch
        print(line)


def _maybe_update() -> None:
    """Phase 6.1: run the narrated update flow before any UI comes up.
    Disabled unless IRON_FRONT_UPDATE_URL is set, and every failure just
    falls through to the game -- an updater must never be the thing that
    keeps a player offline."""
    from iron_front.client.update import (
        SoundPackUpdateConfig,
        UpdateConfig,
        run_sound_pack_update_flow,
        run_update_flow,
    )

    app_config = UpdateConfig.from_env()
    if not app_config.base_url:
        return
    try:
        from iron_front.client.speech.tts import Priority, SpeechEngine

        engine = SpeechEngine()
        narrate = lambda text: engine.output(text, priority=Priority.NORMAL)
    except Exception:  # noqa: BLE001 -- narration is best effort; console wins
        narrate = print
    # The sound archive first: it's the bigger, more frequent ship, and
    # a swap here is picked up by THIS launch (the pack opens later, in
    # the session's run()).
    pack_config = SoundPackUpdateConfig.from_env()
    if pack_config.enabled:
        run_sound_pack_update_flow(pack_config, narrate)
    run_update_flow(app_config, narrate)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        crash_log = _write_crash_log()
        if sys.platform == "win32" and not os.environ.get("IRON_FRONT_NO_ERROR_DIALOG"):
            try:
                import ctypes

                detail = f"\n\nDetails were written to:\n{crash_log}" if crash_log else ""
                ctypes.windll.user32.MessageBoxW(
                    0,
                    f"Iron Front could not start.{detail}",
                    "Iron Front startup error",
                    0x10,
                )
            except Exception:  # noqa: BLE001, S110 -- last-resort crash reporting
                pass
        raise
