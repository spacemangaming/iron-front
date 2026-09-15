"""Pooled 3D sound sources on top of AudioEngine (Phase 1.7): reuse a
persistent channel per source key for moving/looping sounds instead of
reloading and re-playing every tick, and cap concurrent voices so far-off
noise doesn't starve near, gameplay-critical sounds.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from iron_front.client.audio.engine import AudioEngine, SoundCategory

log = logging.getLogger("iron_front.client.audio.pool")

MAX_ACTIVE_SOUNDS = 32
"""Hard cap on concurrent pooled channels -- past this, the least
recently touched source is stopped/evicted to make room for a new one."""


@dataclass
class _PooledSource:
    channel: Any
    category: SoundCategory
    last_touched: int  # monotonic tick counter, for LRU eviction


class SoundPool:
    def __init__(self, engine: AudioEngine, max_active: int = MAX_ACTIVE_SOUNDS) -> None:
        self.engine = engine
        self.max_active = max_active
        self._sources: dict[str, _PooledSource] = {}
        self._failed_keys: set[str] = set()
        self._tick = 0

    def update_or_play(
        self,
        key: str,
        path: str,
        category: SoundCategory,
        position: tuple[float, float, float],
        loop: bool = True,
        velocity: tuple[float, float, float] | None = None,
    ) -> None:
        """Start a sound for `key` if not already playing; if it is, just
        move it (no reload -- that's the point of pooling). A missing/bad
        file (content pipeline, README §7/§7a, isn't built yet -- not
        every sound key resolves to a real asset on disk) logs a warning
        once and is remembered so a looping caller like ambience -- which
        calls this every frame while the listener's in the zone -- doesn't
        retry the same failing load 60 times a second forever.

        `velocity` (world units/second) rides the same 3D-attributes
        update as position and feeds FMOD's doppler -- the whole reason a
        vehicle flyby rises in pitch as it closes and falls as it passes.
        Like position it's applied to an existing channel too, so an
        accelerating vehicle's doppler tracks between param updates."""
        self._tick += 1
        existing = self._sources.get(key)
        if existing is not None:
            existing.channel.position = list(position)
            if velocity is not None:
                existing.channel.velocity = list(velocity)
            existing.last_touched = self._tick
            return
        if key in self._failed_keys:
            return

        if len(self._sources) >= self.max_active:
            self._evict_oldest()

        try:
            channel = self.engine.play(
                path, category, position=position, loop=loop, velocity=velocity
            )
        except Exception:
            log.warning("could not play sound %r for key %r", path, key, exc_info=True)
            self._failed_keys.add(key)
            return
        self._sources[key] = _PooledSource(
            channel=channel, category=category, last_touched=self._tick
        )

    def set_channel_params(
        self,
        key: str,
        *,
        volume: float | None = None,
        pitch: float | None = None,
        velocity: tuple[float, float, float] | None = None,
    ) -> None:
        """Adjust a currently-pooled channel's volume/pitch/velocity in
        place, e.g. a vehicle engine loop's speed-dependent pitch -- a
        no-op if `key` isn't currently playing (already stopped, or never
        started)."""
        source = self._sources.get(key)
        if source is None:
            return
        if volume is not None:
            source.channel.volume = volume
        if pitch is not None:
            source.channel.pitch = pitch
        if velocity is not None:
            source.channel.velocity = list(velocity)

    def stop(self, key: str) -> None:
        source = self._sources.pop(key, None)
        if source is not None:
            source.channel.stop()

    def stop_all_except(self, keys: set[str]) -> None:
        """Stop any pooled sound whose key isn't in `keys` -- e.g. entities
        that left interest range this tick."""
        for key in list(self._sources):
            if key not in keys:
                self.stop(key)

    def stop_stale(self, prefix: str, keep_keys: set[str]) -> None:
        """Like stop_all_except, but scoped to keys starting with `prefix`
        -- lets independent callers (entity sounds, ambience zones) share
        one pool without stepping on each other's keys."""
        for key in list(self._sources):
            if key.startswith(prefix) and key not in keep_keys:
                self.stop(key)

    def _evict_oldest(self) -> None:
        if not self._sources:
            return
        oldest_key = min(self._sources, key=lambda k: self._sources[k].last_touched)
        self.stop(oldest_key)

    @property
    def active_keys(self) -> set[str]:
        return set(self._sources)

    @property
    def active_count(self) -> int:
        return len(self._sources)
