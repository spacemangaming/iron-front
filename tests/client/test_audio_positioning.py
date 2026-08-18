from __future__ import annotations

from unittest.mock import MagicMock

from iron_front.client.audio.engine import SoundCategory
from iron_front.client.audio.pool import SoundPool
from iron_front.client.audio.positioning import sync_entity_sounds


def moving_entity_sound(entity: dict):
    if entity.get("state") == "alive" and entity.get("moving"):
        return ("footstep_loop.wav", SoundCategory.MOVEMENT)
    return None


def test_visible_moving_entity_gets_a_pooled_sound():
    pool = SoundPool(MagicMock())
    entities = [{"id": 1, "x": 1, "y": 2, "z": 0, "state": "alive", "moving": True}]
    sync_entity_sounds(pool, entities, moving_entity_sound)
    assert pool.active_keys == {"entity:1"}


def test_entity_with_no_sound_is_skipped():
    pool = SoundPool(MagicMock())
    entities = [{"id": 1, "x": 0, "y": 0, "z": 0, "state": "alive", "moving": False}]
    sync_entity_sounds(pool, entities, moving_entity_sound)
    assert pool.active_keys == set()


def test_entity_leaving_visible_set_stops_its_sound():
    pool = SoundPool(MagicMock())
    entities = [{"id": 1, "x": 0, "y": 0, "z": 0, "state": "alive", "moving": True}]
    sync_entity_sounds(pool, entities, moving_entity_sound)
    assert pool.active_keys == {"entity:1"}

    sync_entity_sounds(pool, [], moving_entity_sound)  # 1 no longer visible
    assert pool.active_keys == set()


def test_updates_position_without_replaying():
    engine = MagicMock()
    pool = SoundPool(engine)
    entities = [{"id": 1, "x": 0, "y": 0, "z": 0, "state": "alive", "moving": True}]
    sync_entity_sounds(pool, entities, moving_entity_sound)
    entities[0]["x"] = 10
    sync_entity_sounds(pool, entities, moving_entity_sound)

    engine.play.assert_called_once()  # only played once despite two syncs


def test_does_not_touch_non_entity_pooled_keys():
    pool = SoundPool(MagicMock())
    pool.update_or_play("ambience:0", "wind.wav", SoundCategory.AMBIENCE, (0, 0, 0))
    sync_entity_sounds(pool, [], moving_entity_sound)
    assert pool.active_keys == {"ambience:0"}
