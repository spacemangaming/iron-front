"""Translate server StateDelta entities into pooled 3D sound updates
(Phase 1.7). Kept separate from SoundPool so the "what sound for this
entity" policy is swappable without touching pooling/eviction mechanics.
"""
from __future__ import annotations

from collections.abc import Callable

from iron_front.client.audio.engine import SoundCategory
from iron_front.client.audio.pool import SoundPool

ENTITY_KEY_PREFIX = "entity:"

SoundForEntity = Callable[[dict], tuple[str, SoundCategory] | None]
"""Given an entity's state dict (as sent in StateDelta.entities), return
the (sound_path, category) it should be continuously emitting, or None
for silence (e.g. an idle, grounded entity emitting no loop)."""


def sync_entity_sounds(
    pool: SoundPool, entities: list[dict], sound_for_entity: SoundForEntity
) -> None:
    """Update/start a pooled looping sound per visible entity, and stop
    pooled entity sounds for anything no longer in this tick's visible set
    (e.g. it left interest range, per §4 -- audio must follow visibility)."""
    active_keys: set[str] = set()
    for entity in entities:
        sound = sound_for_entity(entity)
        if sound is None:
            continue
        path, category = sound
        key = f"{ENTITY_KEY_PREFIX}{entity['id']}"
        pool.update_or_play(key, path, category, (entity["x"], entity["y"], entity["z"]))
        active_keys.add(key)
    pool.stop_stale(ENTITY_KEY_PREFIX, active_keys)
