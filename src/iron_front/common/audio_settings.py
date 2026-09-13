"""Per-category audio verbosity (Phase 8, README §6): the toggles are
FMOD channel-group volumes, persisted like the chat toggles and edited
through an F12 spoken menu. Pure state + best-effort JSON -- a lost
settings file never costs someone their game.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)

VOLUME_STEP = 0.1
"""One press of left/right in the F12 menu: 10% of a bus. Small enough
to be deliberate, big enough to be heard."""


class AudioVerbosity:
    """Per-SoundCategory volume (0.0..1.0) for this client."""

    def __init__(self, volumes: dict[str, float] | None = None) -> None:
        self.volumes: dict[str, float] = volumes or {}

    def volume_for(self, category: str) -> float:
        value = self.volumes.get(category, 1.0)
        return max(0.0, min(1.0, float(value)))

    def adjust(self, category: str, delta: float) -> float:
        """One menu step. Clamps at both ends; returns the new value so
        the caller speaks it."""
        new = max(0.0, min(1.0, self.volume_for(category) + delta))
        self.volumes[category] = round(new, 2)
        return new

    def toggle_mute(self, category: str) -> float:
        """Enter: full volume <-> silence (the two states that matter
        when you can't glance at a mixer)."""
        if self.volume_for(category) > 0.0:
            self.volumes[category] = 0.0
            return 0.0
        self.volumes[category] = 1.0
        return 1.0

    def save(self, path: Path | None) -> None:
        if path is None:
            return
        try:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.volumes), encoding="utf-8")
        except OSError:
            log.debug("audio settings not persisted", exc_info=True)

    @classmethod
    def load(cls, path: Path | None) -> AudioVerbosity:
        if path is None:
            return cls()
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return cls(volumes={str(k): float(v) for k, v in dict(data).items()})
        except (OSError, ValueError, TypeError, AttributeError):
            return cls()
