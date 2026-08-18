# Vendored binaries

| File | Source | Version |
|---|---|---|
| `fmod.dll`, `fmodstudio.dll` | ZHA reference tree (`references/zero_hour_assault_src/third_party/fmod/`) | FMOD Core **2.3.14** (build 164239) |
| `SRAL.dll` | ZHA reference tree | — |
| `nvdaControllerClient.dll` | ZHA reference tree | — |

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

Not yet verified: whether `pyfmodex`'s ctypes struct layouts (built against
the 2.02.x API) are fully binary-compatible with 2.03.x beyond `System`
creation/init -- exercise the rest of the API surface (sound loading, 3D
positioning, channel groups) before relying on this pairing for real content.
If issues turn up, replacing this `fmod.dll` with an actual FMOD 2.02.x
build (matching what `pyfmodex` was written against) is the safer fix.
