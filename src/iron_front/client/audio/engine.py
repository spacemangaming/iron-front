"""FMOD-backed audio engine (Phase 1.6), ported from ZHA's audio/fmod_audio.py.

FMOD only ships here as Windows DLLs (see client/third_party/), so
importing this module is safe on any platform, but constructing an
AudioEngine requires Windows + a working pyfmodex/fmod.dll pairing.

Note on "HRTF": the reference comment claims binaural HRTF spatialization,
but what it (and this port) actually configures is FMOD's standard stereo
speaker mode + 3D panning -- real HRTF needs an explicit spatializer
plugin, which isn't wired up yet. Panning/distance attenuation works;
true binaural filtering doesn't yet.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

try:
    import pyfmodex
    from pyfmodex.enums import DSP_TYPE, SPEAKERMODE
    from pyfmodex.flags import INIT_FLAGS, MODE
    from pyfmodex.structobject import Structobject

    FMOD_AVAILABLE = True
except (OSError, RuntimeError):
    # DLL not loadable: OSError on Linux (no libfmod.so), RuntimeError on
    # Windows (pyfmodex wraps its own lookup failure) -- e.g. when the
    # third_party/ DLL directory hasn't been registered yet via
    # dll_bootstrap.bootstrap(), or FMOD just isn't available on this box.
    FMOD_AVAILABLE = False

# Pinned to the vendored fmod.dll (2.3.14) -- see client/third_party/README.md.
# pyfmodex's own default targets FMOD 2.02.30 and fails HEADER MISMATCH here.
FMOD_HEADER_VERSION = 0x0002030E


class SoundCategory(StrEnum):
    """README §6 audio categories -- each gets its own FMOD channel group
    and rolloff curve, so a per-category verbosity toggle just mutes/adjusts
    a bus rather than needing per-sound logic."""

    MOVEMENT = "movement"
    COMBAT = "combat"
    AMBIENCE = "ambience"
    UI = "ui"
    VOICE = "voice"
    VEHICLE = "vehicle"
    """Vehicle engine loops and destruction (Phase 2.5). Split from
    MOVEMENT -- which vehicle sounds originally piggybacked on -- because
    a vehicle has to be audible from far outside footstep range: the
    distant engine noise of an approaching tank, and especially a jet,
    IS the awareness cue (README §7c calls fixed-wing the hardest
    accessibility case). A footstep-scale rolloff can't serve both."""


@dataclass(frozen=True, slots=True)
class Rolloff:
    """3D min/max distance in world units (README §6a: footsteps roll off
    fast/short range, explosions/vehicles carry much further)."""

    min_distance: float
    max_distance: float


DEFAULT_ROLLOFF: dict[SoundCategory, Rolloff] = {
    SoundCategory.MOVEMENT: Rolloff(min_distance=1.0, max_distance=15.0),
    SoundCategory.COMBAT: Rolloff(min_distance=2.0, max_distance=120.0),
    SoundCategory.AMBIENCE: Rolloff(min_distance=5.0, max_distance=60.0),
    SoundCategory.UI: Rolloff(min_distance=1.0, max_distance=1.0),  # non-positional
    SoundCategory.VOICE: Rolloff(min_distance=1.0, max_distance=40.0),
    SoundCategory.VEHICLE: Rolloff(min_distance=10.0, max_distance=250.0),
}


def listener_forward_vector(facing_deg: float) -> tuple[float, float, float]:
    """Compass facing to an FMOD forward vector -- matches common/rotation's
    bearing convention (0=north/+y, 90=east/+x)."""
    theta = math.radians(facing_deg)
    return (math.sin(theta), math.cos(theta), 0.0)


class AudioEngine:
    def __init__(self, header_version: int = FMOD_HEADER_VERSION) -> None:
        if not FMOD_AVAILABLE:
            raise RuntimeError(
                "pyfmodex/fmod.dll not available on this platform -- the audio "
                "engine requires Windows with the vendored FMOD DLLs "
                "(see client/third_party/README.md)"
            )
        self._header_version = header_version
        self.system: Any = None
        self.groups: dict[SoundCategory, Any] = {}
        self.group_volumes: dict[SoundCategory, float] = {}
        self.echo_dsp: Any = None
        self.lowpass_dsp: Any = None
        self.limiter_dsp: Any = None
        self._sound_cache: dict[str, Any] = {}

    def init(self, max_channels: int = 1024, driver_id: int | None = None) -> None:
        self.system = pyfmodex.System(header_version=self._header_version)
        if driver_id is not None and 0 <= driver_id < self.system.num_drivers:
            self.system.driver = driver_id
        self.system.software_format = Structobject(
            sample_rate=48000, speaker_mode=SPEAKERMODE.STEREO, raw_speakers=0
        )
        # FMOD defaults to a left-handed 3D coordinate system. Our world
        # convention (common/rotation.py: +x east/right, +y north/forward,
        # +z up) is right-handed -- without this flag FMOD's forward/up ->
        # right cross product comes out backwards and pans sources to the
        # wrong ear (verified: a source at +x panned to the *left* speaker
        # instead of the right one until this was added).
        self.system.init(maxchannels=max_channels, flags=INIT_FLAGS.THREED_RIGHTHANDED)

        self.system.threed_settings.doppler_scale = 1.0
        self.system.threed_settings.distance_factor = 1.0
        self.system.threed_settings.rolloff_scale = 1.0

        self.echo_dsp = self.system.create_dsp_by_type(DSP_TYPE.ECHO)
        self.echo_dsp.bypass = True
        self.system.master_channel_group.add_dsp(0, self.echo_dsp)

        self.lowpass_dsp = self.system.create_dsp_by_type(DSP_TYPE.LOWPASS)
        self.lowpass_dsp.bypass = True
        self.system.master_channel_group.add_dsp(1, self.lowpass_dsp)

        # Always on (not bypassed): with several loud one-shots able to
        # land in the same instant now (explosions, gunfire, footsteps,
        # hit cues), the summed signal can exceed 0dB with nothing to
        # catch it -- heard live as crackling/popping (2026-08-23). A
        # limiter on the master bus is the standard fix: it smoothly caps
        # peaks instead of letting them hard-clip.
        self.limiter_dsp = self.system.create_dsp_by_type(DSP_TYPE.LIMITER)
        self.system.master_channel_group.add_dsp(2, self.limiter_dsp)

        for category in SoundCategory:
            group = self.system.create_channel_group(category.value)
            self.groups[category] = group
            self.group_volumes[category] = 1.0

    def update(self) -> None:
        self.system.update()

    def set_listener_position(
        self,
        x: float,
        y: float,
        z: float,
        facing_deg: float = 0.0,
        velocity: tuple[float, float, float] | None = None,
    ) -> None:
        """`velocity` (world units/second) feeds FMOD's doppler -- without
        it a jet flyby is a static pan+volume fade; with it, the rising
        pitch as it closes and the drop as it passes are the strongest
        single distance/speed cue an aircraft has."""
        forward = listener_forward_vector(facing_deg)
        listener = self.system.listener(0)
        listener.position = [x, y, z]
        if velocity is not None:
            listener.velocity = list(velocity)
        listener.set_orientation(forward=list(forward), up=[0.0, 0.0, 1.0])

    def load_sound(self, path: str | Path, stream: bool = False) -> Any:
        key = str(path)
        if not stream and key in self._sound_cache:
            return self._sound_cache[key]
        sound = self.system.create_stream(key) if stream else self.system.create_sound(key)
        if not stream:
            self._sound_cache[key] = sound
        return sound

    def play(
        self,
        path: str | Path,
        category: SoundCategory,
        position: tuple[float, float, float] | None = None,
        loop: bool = False,
        stream: bool = False,
        velocity: tuple[float, float, float] | None = None,
    ) -> Any:
        sound = self.load_sound(path, stream=stream)
        if loop:
            sound.mode = MODE.LOOP_NORMAL
            sound.loop_count = -1

        channel = self.system.play_sound(sound, channel_group=self.groups[category], paused=True)
        if position is not None:
            channel.mode = MODE.THREED
            channel.position = list(position)
            if velocity is not None:
                channel.velocity = list(velocity)
            rolloff = DEFAULT_ROLLOFF[category]
            channel.min_distance = rolloff.min_distance
            channel.max_distance = rolloff.max_distance
        channel.paused = False
        return channel

    def set_occlusion(self, channel: Any, amount: float) -> None:
        """Muffle one playing channel, 0.0 (clear) to 1.0 (fully blocked).

        Uses FMOD's own 3D occlusion rather than a hand-rolled lowpass so
        the filtering stays consistent with its distance/rolloff model --
        an occluded sound should still read as coming from where it is,
        just muffled.
        """
        if channel is None:
            return
        amount = max(0.0, min(1.0, amount))
        # Reverb occlusion is left at zero: damping the reverb tail as
        # well makes a smoked room sound *smaller*, which is misleading
        # when room size is a navigation cue.
        channel.set_3d_occlusion(amount, 0.0)

    def clear_sound_cache(self) -> None:
        for sound in self._sound_cache.values():
            sound.release()
        self._sound_cache.clear()

    def set_category_volume(self, category: SoundCategory, volume: float) -> None:
        """Phase 8: the per-category verbosity toggle IS this -- a bus
        (channel group) volume, not per-sound logic. 0.0 is a spoken
        "muted" without touching what the game sends."""
        volume = max(0.0, min(1.0, volume))
        self.group_volumes[category] = volume
        if category in self.groups:
            self.groups[category].volume = volume

    def category_volume(self, category: SoundCategory) -> float:
        return self.group_volumes.get(category, 1.0)

    def close(self) -> None:
        self.clear_sound_cache()
        if self.system is not None:
            self.system.close()
            self.system = None
