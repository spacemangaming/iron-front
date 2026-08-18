"""Speech layer over Prism (Phase 1.8).

Replaces the originally-planned accessible_output2/SRAL pairing: Prism
unifies SRAL, Tolk, SpeechCore, and UniversalSpeech into one cross-platform
API (Windows/macOS/Linux/Android/Web) and auto-detects real screen readers
(NVDA, JAWS, VoiceOver, Orca, ...) plus TTS engines, so no vendored DLL is
needed here -- client/third_party/ now only carries FMOD.
"""
from __future__ import annotations

from enum import IntEnum

import prism
from prism.common import PrismNotImplementedError


class Priority(IntEnum):
    """README §6: combat callouts pre-empt ambient chatter -- only COMBAT
    interrupts in-flight speech, everything else queues behind it."""

    AMBIENT = 0
    NORMAL = 1
    COMBAT = 2


class SpeechEngine:
    """Wraps a single Prism backend.

    `speak()` is the direct/low-latency path (combat callouts, movement
    cues -- README §6's "fired directly rather than routed through a UI
    control's accessible name"). `output()` routes through the screen
    reader's own announce queue (same name/semantics as accessible_output2,
    which this replaces) -- use it for menu/UI narration.
    """

    def __init__(self, backend_id: prism.BackendId | None = None) -> None:
        self._context = prism.Context()
        self._backend: prism.Backend = (
            self._context.acquire(backend_id)
            if backend_id is not None
            else self._context.acquire_best()
        )

    @property
    def backend_name(self) -> str:
        return self._backend.name

    @property
    def speaking(self) -> bool | None:
        """Whether the backend is currently speaking, or None if this
        backend doesn't support the query (verified: NVDA doesn't)."""
        try:
            return self._backend.speaking
        except PrismNotImplementedError:
            return None

    def speak(self, text: str, priority: Priority = Priority.NORMAL) -> None:
        if not text:
            return
        self._backend.speak(text, interrupt=priority is Priority.COMBAT)

    def output(self, text: str, priority: Priority = Priority.NORMAL) -> None:
        if not text:
            return
        self._backend.output(text, interrupt=priority is Priority.COMBAT)

    def stop(self) -> None:
        self._backend.stop()

    def pause(self) -> None:
        self._backend.pause()

    def resume(self) -> None:
        self._backend.resume()
