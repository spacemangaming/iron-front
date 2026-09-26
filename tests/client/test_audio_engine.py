"""Platform-independent parts of the audio engine. Actual FMOD init/playback
can only run on Windows with the vendored DLLs -- verified separately (see
client/third_party/README.md), not here.
"""
from __future__ import annotations

import pytest

from iron_front.client.audio.engine import (
    DEFAULT_ROLLOFF,
    FMOD_AVAILABLE,
    SoundCategory,
    listener_forward_vector,
)


def test_every_category_has_a_rolloff():
    for category in SoundCategory:
        assert category in DEFAULT_ROLLOFF


def test_movement_rolls_off_shorter_than_combat():
    assert DEFAULT_ROLLOFF[SoundCategory.MOVEMENT].max_distance < DEFAULT_ROLLOFF[SoundCategory.COMBAT].max_distance


def test_listener_forward_north():
    x, y, z = listener_forward_vector(0)
    assert x == pytest.approx(0, abs=1e-9)
    assert y == pytest.approx(1)
    assert z == 0


def test_listener_forward_east():
    x, y, _z = listener_forward_vector(90)
    assert x == pytest.approx(1)
    assert y == pytest.approx(0, abs=1e-9)


def test_listener_forward_matches_rotation_move():
    from iron_front.common import rotation

    for deg in (0, 45, 90, 180, 270):
        fx, fy, _ = listener_forward_vector(deg)
        moved = rotation.move(0, 0, 0, deg)
        assert fx == pytest.approx(moved.x)
        assert fy == pytest.approx(moved.y)


def test_engine_construction_fails_clearly_when_fmod_unavailable():
    if FMOD_AVAILABLE:
        pytest.skip("FMOD is available on this platform; nothing to assert here")
    from iron_front.client.audio.engine import AudioEngine

    with pytest.raises(RuntimeError, match="pyfmodex/fmod.dll not available"):
        AudioEngine()


def test_vehicle_category_rolls_off_far_beyond_movement():
    # A vehicle has to be audible from far outside footstep range -- the
    # distant engine noise of an approaching tank (and especially a jet)
    # is the awareness cue, which is why VEHICLE is its own bus rather
    # than piggybacking on MOVEMENT (Phase 2.5).
    rolloff = DEFAULT_ROLLOFF
    assert rolloff[SoundCategory.VEHICLE].max_distance > rolloff[SoundCategory.COMBAT].max_distance
    assert rolloff[SoundCategory.VEHICLE].max_distance > rolloff[SoundCategory.MOVEMENT].max_distance


def test_audio_engine_driver_id_selection():
    if not FMOD_AVAILABLE:
        pytest.skip("FMOD is not available on this platform")
    from iron_front.client.dll_bootstrap import bootstrap
    bootstrap()
    from iron_front.client.audio.engine import AudioEngine

    engine = AudioEngine()
    engine.init(driver_id=0)
    assert engine.system is not None
    assert engine.system.driver == 0
    engine.system.close()
    engine.system.release()
