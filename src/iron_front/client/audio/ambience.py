"""Ambience zone triggering (Phase 1.7): start/stop a map's `amb` loops
based on whether the local listener is currently inside their bounds.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from iron_front.client.audio.engine import SoundCategory
from iron_front.client.audio.pool import SoundPool
from iron_front.common.mapformat import MapData

AMBIENCE_KEY_PREFIX = "ambience:"


def sync_ambience(
    pool: SoundPool,
    map_data: MapData,
    listener_x: float,
    listener_y: float,
    listener_z: float,
    sounds_dir: Path,
    path_for: Callable[[str], str] | None = None,
) -> None:
    """`path_for` (Phase 2.7) maps a sound filename to where it plays
    from -- the sealed archive when the client has one attached, the raw
    sounds/ directory otherwise. Defaults to the directory."""
    if path_for is None:
        path_for = lambda filename: str(sounds_dir / filename)
    active_keys: set[str] = set()
    for index, sound in enumerate(map_data.sounds):
        if sound.positional:
            continue  # `src` -- a positioned point emitter, not ambience
        if not sound.bounds.contains(listener_x, listener_y, listener_z):
            continue
        key = f"{AMBIENCE_KEY_PREFIX}{index}"
        # 2D ambience has no meaningful 3D position -- center it on the
        # listener so it never pans or attenuates with distance.
        pool.update_or_play(
            key,
            path_for(sound.filename),
            SoundCategory.AMBIENCE,
            (listener_x, listener_y, listener_z),
        )
        active_keys.add(key)
    pool.stop_stale(AMBIENCE_KEY_PREFIX, active_keys)
