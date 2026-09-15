from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from iron_front.client.audio.engine import SoundCategory
from iron_front.client.audio.pool import SoundPool


@pytest.fixture
def fake_engine():
    return MagicMock()


def test_first_call_plays_a_new_channel(fake_engine):
    pool = SoundPool(fake_engine)
    pool.update_or_play("e1", "footstep.wav", SoundCategory.MOVEMENT, (1, 2, 3))
    fake_engine.play.assert_called_once_with(
        "footstep.wav", SoundCategory.MOVEMENT, position=(1, 2, 3), loop=True, velocity=None
    )
    assert pool.active_count == 1


def test_second_call_with_same_key_moves_instead_of_replaying(fake_engine):
    pool = SoundPool(fake_engine)
    pool.update_or_play("e1", "engine_loop.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    channel = fake_engine.play.return_value
    pool.update_or_play("e1", "engine_loop.wav", SoundCategory.MOVEMENT, (5, 5, 5))

    fake_engine.play.assert_called_once()  # not called again
    assert channel.position == [5, 5, 5]


def test_stop_removes_and_stops_channel(fake_engine):
    pool = SoundPool(fake_engine)
    pool.update_or_play("e1", "x.wav", SoundCategory.AMBIENCE, (0, 0, 0))
    channel = fake_engine.play.return_value
    pool.stop("e1")
    channel.stop.assert_called_once()
    assert pool.active_count == 0


def test_stop_unknown_key_is_a_no_op(fake_engine):
    pool = SoundPool(fake_engine)
    pool.stop("nonexistent")  # should not raise


def test_stop_all_except_removes_others(fake_engine):
    pool = SoundPool(fake_engine)
    pool.update_or_play("a", "a.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    pool.update_or_play("b", "b.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    pool.update_or_play("c", "c.wav", SoundCategory.MOVEMENT, (0, 0, 0))

    pool.stop_all_except({"b"})
    assert pool.active_keys == {"b"}


def test_evicts_least_recently_touched_when_at_capacity(fake_engine):
    pool = SoundPool(fake_engine, max_active=2)
    pool.update_or_play("a", "a.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    pool.update_or_play("b", "b.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    # touch "a" again so "b" becomes the least-recently-touched
    pool.update_or_play("a", "a.wav", SoundCategory.MOVEMENT, (1, 0, 0))

    pool.update_or_play("c", "c.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    assert pool.active_keys == {"a", "c"}
    assert pool.active_count == 2


def test_stop_stale_only_affects_matching_prefix(fake_engine):
    pool = SoundPool(fake_engine)
    pool.update_or_play("entity:1", "a.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    pool.update_or_play("entity:2", "b.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    pool.update_or_play("ambience:zone1", "wind.wav", SoundCategory.AMBIENCE, (0, 0, 0))

    pool.stop_stale("entity:", keep_keys={"entity:1"})
    assert pool.active_keys == {"entity:1", "ambience:zone1"}


def test_max_active_is_never_exceeded_across_many_sources(fake_engine):
    pool = SoundPool(fake_engine, max_active=5)
    for i in range(20):
        pool.update_or_play(f"s{i}", "x.wav", SoundCategory.COMBAT, (i, 0, 0))
    assert pool.active_count == 5


def test_a_missing_or_bad_sound_file_does_not_raise(fake_engine):
    fake_engine.play.side_effect = RuntimeError("FILE NOTFOUND")
    pool = SoundPool(fake_engine)
    pool.update_or_play("ambience:0", "missing.ogg", SoundCategory.AMBIENCE, (0, 0, 0))
    assert pool.active_count == 0


def test_a_failed_key_is_not_retried_every_frame(fake_engine):
    # sync_ambience calls update_or_play every frame while the listener is
    # in a zone -- a failing load must not re-attempt engine.play() (and
    # the FMOD error that goes with it) 60 times a second forever.
    fake_engine.play.side_effect = RuntimeError("FILE NOTFOUND")
    pool = SoundPool(fake_engine)
    for _ in range(5):
        pool.update_or_play("ambience:0", "missing.ogg", SoundCategory.AMBIENCE, (0, 0, 0))
    fake_engine.play.assert_called_once()


def test_set_channel_params_adjusts_volume_and_pitch(fake_engine):
    pool = SoundPool(fake_engine)
    pool.update_or_play("entity:9", "engine.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    channel = fake_engine.play.return_value
    pool.set_channel_params("entity:9", volume=0.45, pitch=1.2)
    assert channel.volume == 0.45
    assert channel.pitch == 1.2


def test_set_channel_params_partial_update_leaves_the_other_alone(fake_engine):
    pool = SoundPool(fake_engine)
    pool.update_or_play("entity:9", "engine.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    channel = fake_engine.play.return_value
    pool.set_channel_params("entity:9", volume=0.45)
    assert channel.volume == 0.45
    pool.set_channel_params("entity:9", pitch=1.2)
    assert channel.pitch == 1.2
    assert channel.volume == 0.45  # untouched by the pitch-only call


def test_set_channel_params_on_unknown_key_is_a_no_op(fake_engine):
    pool = SoundPool(fake_engine)
    pool.set_channel_params("nonexistent", volume=0.5, pitch=1.5)  # should not raise


def test_a_different_key_is_still_attempted_after_another_key_fails(fake_engine):
    fake_engine.play.side_effect = [RuntimeError("FILE NOTFOUND"), MagicMock()]
    pool = SoundPool(fake_engine)
    pool.update_or_play("ambience:0", "missing.ogg", SoundCategory.AMBIENCE, (0, 0, 0))
    pool.update_or_play("ambience:1", "ok.ogg", SoundCategory.AMBIENCE, (0, 0, 0))
    assert pool.active_keys == {"ambience:1"}


def test_velocity_rides_the_first_play(fake_engine):
    pool = SoundPool(fake_engine)
    pool.update_or_play(
        "e1", "engine_loop.wav", SoundCategory.MOVEMENT, (0, 0, 0), velocity=(1.0, 2.0, 0.0)
    )
    fake_engine.play.assert_called_once_with(
        "engine_loop.wav",
        SoundCategory.MOVEMENT,
        position=(0, 0, 0),
        loop=True,
        velocity=(1.0, 2.0, 0.0),
    )


def test_velocity_updates_an_existing_channel_in_place(fake_engine):
    pool = SoundPool(fake_engine)
    pool.update_or_play("e1", "engine_loop.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    channel = fake_engine.play.return_value
    pool.update_or_play("e1", "engine_loop.wav", SoundCategory.MOVEMENT, (5, 5, 5), velocity=(3.0, 0.0, 0.0))
    assert channel.velocity == [3.0, 0.0, 0.0]


def test_set_channel_params_applies_velocity(fake_engine):
    pool = SoundPool(fake_engine)
    pool.update_or_play("e1", "engine_loop.wav", SoundCategory.MOVEMENT, (0, 0, 0))
    channel = fake_engine.play.return_value
    pool.set_channel_params("e1", velocity=(0.0, 4.0, 0.0))
    assert channel.velocity == [0.0, 4.0, 0.0]
