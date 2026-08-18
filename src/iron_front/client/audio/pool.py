"""Pooled 3D sound sources on top of AudioEngine (Phase 1.7): reuse a
persistent channel per source key for moving/looping sounds instead of
reloading and re-playing every tick, and cap concurrent voices so far-off
noise doesn't starve near, gameplay-critical sounds.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from iron_front.client.audio.engine import AudioEngine, SoundCategory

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
        self._tick = 0

    def update_or_play(
        self,
        key: str,
        path: str,
        category: SoundCategory,
        position: tuple[float, float, float],
        loop: bool = True,
    ) -> None:
        """Start a sound for `key` if not already playing; if it is, just
        move it (no reload -- that's the point of pooling)."""
        self._tick += 1
        existing = self._sources.get(key)
        if existing is not None:
            existing.channel.position = list(position)
            existing.last_touched = self._tick
            return

        if len(self._sources) >= self.max_active:
            self._evict_oldest()

        channel = self.engine.play(path, category, position=position, loop=loop)
        self._sources[key] = _PooledSource(
            channel=channel, category=category, last_touched=self._tick
        )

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
