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

    _maybe_update()
    _attribution_splash()

    from iron_front.client.ui.shell import main as shell_main

    shell_main(args.host, args.port)


def _attribution_splash() -> None:
    """FMOD's license wants attribution in the product (plan Phase 7);
    in an audio-first game the honest place is the speakers: spoken once
    before the menu, with a text fallback when there's no TTS. Skippable
    for dev runs via IRON_FRONT_NO_SPLASH."""
    import os

    if os.environ.get("IRON_FRONT_NO_SPLASH"):
        return
    line = "Iron Front. Sound engine: FMOD Studio, by Firelight Technologies."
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
    main()
