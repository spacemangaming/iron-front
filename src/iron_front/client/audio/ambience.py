"""Ambience zone triggering (Phase 1.7): start/stop a map's `amb` loops
based on whether the local listener is currently inside their bounds.
"""
from __future__ import annotations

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
) -> None:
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
            str(sounds_dir / sound.filename),
            SoundCategory.AMBIENCE,
            (listener_x, listener_y, listener_z),
        )
        active_keys.add(key)
    pool.stop_stale(AMBIENCE_KEY_PREFIX, active_keys)
