# Vendored binaries

| File | Source | Version |
|---|---|---|
| `fmod.dll`, `fmodstudio.dll` | ZHA reference tree (`references/zero_hour_assault_src/third_party/fmod/`) | FMOD Core **2.3.14** (build 164239) |

`SRAL.dll` and `nvdaControllerClient.dll` were vendored here in Phase 0.1 but
removed once Phase 1.8 switched the speech layer to **Prism**
(`prismatoid` on PyPI, see `client/speech/tts.py`) -- Prism unifies SRAL,
Tolk, SpeechCore, and UniversalSpeech into one pip-installable,
cross-platform API and auto-detects real screen readers, so no DLL
vendoring is needed for speech anymore.

## FMOD version pinning (verified 2026-08-18)

`pyfmodex` 0.7.2's default `header_version` (`0x00020230`, i.e. FMOD 2.02.30)
does **not** match this vendored `fmod.dll` and fails with `HEADER MISMATCH`
on `System.Create`. This DLL requires the header version to be passed
explicitly:

```python
system = pyfmodex.System(header_version=0x0002030E)  # matches fmod.dll 2.3.14
```

Verified working end-to-end on a real Windows Python 3.12 venv: DLL loads via
`dll_bootstrap.bootstrap()`, `System.init()` succeeds, reports
`system.version == 0x20314`.

**Update:** the rest of the API surface has now been exercised too --
`client/audio/engine.py`'s `AudioEngine` was run end-to-end on real Windows
Python (init, 5 channel groups, echo/lowpass DSPs, listener positioning,
loading and 3D-playing a real `.wav` from disk with per-category rolloff,
clean shutdown). All worked. Two API differences from the reference's older
pyfmodex version, fixed in the port:

- No `System.set_3d_listener_attributes()` in 0.7.2 -- use
  `system.listener(0)`, then set `.position` and call `.set_orientation()`.
- The `import pyfmodex` failure mode differs by platform: `OSError` on Linux
  (`libfmod.so` missing), `RuntimeError` on Windows (pyfmodex wraps its own
  lookup failure) -- `engine.py` catches both to set `FMOD_AVAILABLE`.

Still not exercised: streamed sounds, packed/in-memory loading (Phase 2.7),
DSP bypass toggling in practice, multi-listener setups.

**Update 2:** initial listen test caught a real stereo-panning bug -- a
source placed at +x (our "east/right" convention) came out of the *left*
headphone speaker. Cause: FMOD defaults to a left-handed 3D coordinate
system, but our world convention (`common/rotation.py`: +x right, +y
forward, +z up) is right-handed, so FMOD's internal forward/up -> right
cross product came out inverted. Fixed by passing
`INIT_FLAGS.THREED_RIGHTHANDED` to `System.init()`. Re-verified by ear on
real hardware: a source at x=+10 now plays in the right speaker, x=-10 in
the left.
