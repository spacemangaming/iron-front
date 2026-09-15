"""Onboarding coach (Phase 8, README §9 milestone 8): a spoken,
step-by-step tutorial that watches real play -- it doesn't show text
on a screen, it narrates the next thing to do and advances when the
player actually does it. Steps are confirmed by the same events the
game already produces (a move intent, a where-am-i readout, a sent
chat line), so "do it" and "the game noticed" are the same moment.

Progress persists (resume where you left off, or it stays quiet once
finished). F10 replays the current step, or restarts the tutorial
after completion. Everything here is pure state + best-effort JSON,
no pygame, so it is unit-testable end to end.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

TUTORIAL_STEPS: tuple[tuple[str, str], ...] = (
    (
        "move",
        (
            "Tutorial, step 1 of 6. Movement. Hold the up arrow to walk "
            "forward; you will hear your footsteps change with the ground."
        ),
    ),
    (
        "turn",
        ("Step 2 of 6. Turning. Press Q or E to snap left or right to the nearest compass point."),
    ),
    (
        "where",
        (
            "Step 3 of 6. Orientation. Press F4 any time to hear where you "
            "are: the zone, your coordinates, and which way you face."
        ),
    ),
    (
        "radar",
        ("Step 4 of 6. Probing. Press F6 to hear what is directly ahead -- surface type and distance."),
    ),
    (
        "fire",
        (
            "Step 5 of 6. Combat. Hold Control to fire, R to reload. "
            "Listen for the hit confirmation."
        ),
    ),
    (
        "chat",
        (
            "Step 6 of 6. Chat. Press slash, type a message, press Enter to "
            "send it on the global channel. That's the whole tutorial -- good hunting."
        ),
    ),
)
STEP_INDEX: dict[str, int] = {step_id: i for i, (step_id, _) in enumerate(TUTORIAL_STEPS)}


def default_settings_path() -> Path:
    """Next to the chat toggles (see session._chat_settings_path);
    IRON_FRONT_TUTORIAL_SETTINGS overrides for tests and portable
    installs."""
    override = os.environ.get("IRON_FRONT_TUTORIAL_SETTINGS")
    if override:
        return Path(override)
    return Path.home() / ".iron_front" / "tutorial.json"


class TutorialCoach:
    """Step state + the strings to speak. The session owns the actual
    speaking; the coach only decides what comes next."""

    def __init__(self, step: int = 0, done: bool = False) -> None:
        self.step = step
        self.done = done

    @classmethod
    def load(cls, path: Path | None) -> TutorialCoach:
        if path is None:
            return cls()
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return cls(step=int(data.get("step", 0)), done=bool(data.get("done", False)))
        except (OSError, ValueError, TypeError):
            return cls()  # a broken tutorial file is a fresh tutorial

    def save(self, path: Path | None) -> None:
        if path is None:
            return
        try:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"step": self.step, "done": self.done}), encoding="utf-8")
        except OSError:
            log.debug("tutorial progress not persisted", exc_info=True)

    @property
    def active(self) -> bool:
        return not self.done and self.step < len(TUTORIAL_STEPS)

    def current_instruction(self) -> str | None:
        if not self.active:
            return None
        return TUTORIAL_STEPS[self.step][1]

    def notify(self, event: str) -> list[str]:
        """Feed a gameplay event ("move"/"turn"/"where"/"radar"/"fire"/
        "chat"). Returns the lines to speak: completion, then the next
        step's instruction. Non-matching events (or a finished
        tutorial) return nothing."""
        if not self.active or STEP_INDEX.get(event) != self.step:
            return []
        finished_step, _ = TUTORIAL_STEPS[self.step]
        lines = []
        if self.step + 1 < len(TUTORIAL_STEPS):
            self.step += 1
            lines.append(f"Good. {TUTORIAL_STEPS[self.step][1]}")
        else:
            self.done = True
            lines.append("Tutorial complete. Press F10 if you ever want to run it again.")
        self.last_finished = finished_step  # type: ignore[attr-defined]  # informational
        return lines

    def replay_or_restart(self) -> list[str]:
        """F10: speak the current step again; once done, restart from
        step 1."""
        if self.done:
            self.done = False
            self.step = 0
            return ["Tutorial restarted. " + (TUTORIAL_STEPS[0][1])]
        if self.active:
            return [TUTORIAL_STEPS[self.step][1]]
        return []
