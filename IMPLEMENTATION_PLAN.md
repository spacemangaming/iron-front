# Iron Front — Implementation Plan

Companion to `README.md` (the design spec). The README says *what* Iron Front is;
this file says *how it gets built*, in what order, and **which already-working code
from the two reference codebases each piece is adapted from**.

**Decisions taken (2026-08-18):**

| Decision | Choice |
|---|---|
| Reference usage | **Adapt & port** — lift proven modules into `src/iron_front/`, rewriting to the package/asyncio/typed style as they land |
| Client audio | **FMOD via `pyfmodex`** (README §6a) |
| Speech/screen-reader | **Prism** (`prismatoid` on PyPI), not accessible_output2/SRAL -- unifies SRAL/Tolk/SpeechCore/UniversalSpeech, cross-platform, no vendored DLL, verified against live NVDA (decided 2026-08-18) |
| First delivered milestone | **Playable vertical slice** — one map, one weapon, walk/turn/shoot/die/respawn, positional audio + speech, real login |
| Provenance | Both reference codebases are ours; port freely (third-party *libraries* inside them still carry their own licences — see §7) |

---

## 1. Where the project stands today

`src/iron_front/` is a milestone-1 stub, roughly 200 lines of real code:

| File | State |
|---|---|
| `common/protocol.py` | 4-byte length prefix + JSON body. Framing is right; codec is a placeholder |
| `server/entity.py` | `Entity(id, x, y, hp)` + `World` dict. No z-axis, no facing, no collision, no map |
| `server/main.py` | One asyncio TCP server, 20 Hz tick, **broadcasts the full world to everyone** (no interest management) |
| `server/db/models.py` | Postgres schema: `players`, `player_stats`, `inventory`, `staff_actions`, `bans_mutes`, `sessions` — modelled, never queried |
| `client/main.py` | Connects, sends one hardcoded move, logs received packets. No UI, no audio, no speech |
| `migrations/` | Alembic wired up, `0001_initial_schema` present |

So: the skeleton matches the README's architecture, and nothing gameplay-facing exists yet.
Everything gameplay-facing already exists, working, in the two references.

## 2. What the references actually give us

### 2a. Zero Hour Assault (`references/zero_hour_assault_src/`) — the primary donor

A shipped, multiplayer, screen-reader-first audio shooter. Client package under
`src/zero_hour_assault/{audio,core,net,ui,utils}/`, server under
`server/modules/{core,net,entities,utils}/`. Directly relevant assets:

- **FMOD audio, already working** — `audio/fmod_audio.py` initialises `pyfmodex` with
  stereo/HRTF binaural spatialisation, per-sound caching, echo + lowpass DSPs, and
  `third_party/fmod/{fmod.dll,fmodstudio.dll}` is vendored. This is README §6a, done.
- **Speech** — ZHA's `audio/speech.py` drives `SRAL.dll` with interrupt/queue control,
  plus a visual-mode mute; useful as a design reference (interrupt/queue policy shape),
  but Iron Front's actual speech layer (`client/speech/tts.py`) is built on **Prism**
  instead (see decision table above) -- it unifies SRAL/Tolk/SpeechCore/UniversalSpeech
  into one cross-platform, pip-installable API with no DLL vendoring needed, and
  auto-detects real screen readers (verified against live NVDA on Windows).
- **Sound pool + positioning** — `audio/sound_pool.py` (28 KB), `sound_positioning.py`,
  `source.py`: pooled 3D emitters, rolloff, ambience/source lifecycle.
- **Text map format + parsers** — `server/maps/*.map` with a documented directive syntax
  (`platform`, `staircase`, `door`, `src`, `amb`, `chest`, `sign`, `zone`, `reverb`,
  `echo`, wall colliders by tiletype); client parser `utils/map.py` (32 KB, with a
  10-unit spatial grid) and server parser `server/modules/utils/map.py`. This is the
  answer to "what is a map in an audio game" — and its zone/grid indexing is the seed of
  README §4 interest management.
- **Data-driven weapons** — `server/data/weapons/*.json` (~28 weapons) with exactly the
  README §7 field set (`fire_interval`, `range`, `min/max_damage`, `spread`, `mag_size`,
  `ammo_type`, `reload_time`, `bulletfall_*`, `thrown`, `auto`, `bullet`), consumed by
  `server/modules/entities/weapon.py`. Plus `data/match_modes.json`, `data/ranks/ranks.json`,
  `data/npc/loadouts.json`, `data/items/loot_table.json`, `data/characters/*.json`.
- **Asset packing** — `utils/pack_file.py` (`SFPv` container: index of name/offset/length
  + concatenated bodies), `pack_sounds.py`, `unpack_sounds.py`, `utils/pack_lister.py`.
  This is README §7a minus the obfuscation layer.
- **Networking** — `net/network.py` + `server/modules/net/network.py`: WebSocket transport
  with an ENet-style event API (`event_connect/disconnect/receive`), reliable/unreliable
  channels, and a **NaCl public-key handshake** with per-session box encryption.
- **UI shell** — `ui/menu_system.py` + `ui/menu.py` (58 KB combined): spoken menus,
  `ui/input.py` (wx dialogs + keyboard), `utils/virtualizer.py` (accessible text entry with
  caps/cursor readout), `ui/joystick.py`, `ui/key_hold.py`, `ui/visual_hud.py` (sighted-player
  HUD — matters for mixed-audience play).
- **Ops** — `net/updater.py` (version check → download → relaunch, README §8b),
  `server/dashboard/app.py` (83 KB web admin dashboard), `server/telegram_bot.py`,
  `server/modules/utils/performance_monitor.py`, `build_pc.py` (build/packaging),
  `dev_tool.py`, `server/modules/net/zh_net_data_editor.py` (71 KB in-game data editor —
  the ancestor of README §8b's weapon/vehicle editor).
- **Persistence** — `server/modules/utils/db.py`: SQLite with a typed-column registry plus a
  JSON `extra` catch-all, replacing an older flat-file scheme. The column list is a ready-made
  inventory of *what a player actually needs persisted*; the storage engine is what we replace.
- **Entities** — `server/modules/entities/`: `player.py` (115 KB), `weapon.py` (50 KB),
  `npc.py` (58 KB), `grenade.py`, `mine.py`, `timebomb.py`, `motor.py`/`bike.py` (vehicles!),
  `zombie.py`, `mega_boss.py`, `flag.py`, `loot.py`.
- **Support** — `utils/rotation.py` (compass-degree movement/theta math), `utils/vector.py`,
  `utils/translation.py` + `server/lang/*.lng` (i18n), `utils/inventory.py`,
  `server/modules/utils/pathfinder.py`, `zh_nav_scanner.py`.

**What must NOT come across:** the "Dual-Binder Namespace System" documented in ZHA's
`AGENTS.md` §5 — module dicts merged into each other at runtime so every file can see every
global. It is the reason `player.py` is 115 KB and why `import globals as g` is everywhere.
Iron Front keeps explicit imports and passed-in state. Same for the 168 KB
`zh_net_gameplay_2.py`-style splits: port behaviour, not the file layout.

### 2b. City of Division (`references/City of Division source/`) — secondary donor

Older, flatter, mostly single-player-plus-server RPG shooter. Ported for *systems ZHA
lacks*, not for infrastructure:

- `server/skills.py` — skill tree with level thresholds, unlock levels, cooldowns, permanence.
- `server/quests.py` — quest/chapter graph with prerequisites, rewards, cutscene hooks.
- `server/teams.py` — persistent squads: members, invites/requests, leader, shared tokens.
- `server/weapon_attachment.py` — attachment system with per-weapon-class allowances and
  crafting resource costs (an ABC-based design, cleaner than most of the file).
- `server/trap.py`, `server/explosives.py`, `server/shipment.py`, `server/healing.py`,
  `server/armor.py` — deployables/consumables mechanics (README §7b's deployables tier).
- `radar.py` — a genuinely good accessibility idea: casts a probe ray outward along the
  player's facing and plays the wall material's sound where it hits, giving "shape of the
  room" by echo. Worth stealing for the "where am I" hotkey (README §6).
- `map.py` (47 KB client / 93 KB server) — a second, independent take on the same text-map
  concept; useful as a cross-check when finalising Iron Front's map format.
- `virtual_input.py`, `menus.py`, `square_menu.py`, `mega_menu.py`, `slider.py` — alternate
  accessible-UI widgets, notably the slider (settings screens).

Its `sound_lib/` (BASS) and `sound_pool/` are **not** ported — we go FMOD.

---

## 3. Target architecture

```
src/iron_front/
  common/      protocol.py  vectors.py  rotation.py  constants.py  content/ (schemas)
  content/     weapons/*.json  vehicles/*.json  maps/*.map  ranks.json  loadouts.json  loot.json
  server/
    net/       gateway.py  session.py  codec.py  crypto.py
    world/     zone.py  grid.py  entity.py  movement.py  collision.py  interest.py
    combat/    weapon.py  projectile.py  damage.py  deployable.py
    vehicles/  vehicle.py  seats.py
    content/   loader.py  validate.py  hotreload.py
    db/        models.py  session.py  repo/*.py
    staff/     roles.py  actions.py  audit.py  spectate.py
    ops/       metrics.py  console.py
  client/
    audio/     engine.py (FMOD)  pool.py  positioning.py  ambience.py  buses.py
    speech/    tts.py (Prism)  verbosity.py
    ui/        shell.py (wx)  menu.py  virtual_input.py  settings.py  keymap.py
    net/       connection.py  reconciliation.py
    game/      session.py  local_map.py  hud.py  radar.py
    updater/   check.py  apply.py
tools/         pack_sounds.py  unpack_sounds.py  validate_content.py  mapcheck.py
               weapon_editor.py  loadtest.py
```

Rules carried over from README §3: server authoritative for all positions/hits/damage;
clients send intent only; the zone boundary is designed in from day one even while a single
zone worker runs the whole world.

---

## 4. Phases

Each phase lists **tasks**, each task naming its donor source where one exists, and closes
with an **exit test** — the thing that must demonstrably work before moving on.

### Phase 0 — Foundations (prep for the slice)

| # | Task | Donor |
|---|---|---|
| 0.1 | Vendor `third_party/fmod/` (fmod.dll, fmodstudio.dll) into Iron Front; add `pyfmodex`, `msgpack`, `pynacl`, `websockets`, `wxPython` to `pyproject.toml`. **Done differently than planned:** `SRAL.dll`/`nvdaControllerClient.dll` were vendored then removed once Phase 1.8 switched speech to Prism (pip package, no DLL needed) | ZHA root + `third_party/` |
| 0.2 | `common/rotation.py`, `common/vectors.py` — compass math (`move`, `calculate_theta`, distance helpers), typed, with unit tests. Everything downstream depends on this being right | ZHA `utils/rotation.py`, `utils/vector.py` |
| 0.3 | `common/protocol.py` — keep the length prefix, swap JSON for **msgpack**; define typed message envelopes for the three README §5 categories (`intent`, `state_delta`, `announce`) as dataclasses with explicit codecs | ZHA `net/network.py` message conventions |
| 0.4 | Windows DLL bootstrap: `os.add_dll_directory` at client entry point before any ctypes import | ZHA `AGENTS.md` §2B (a real, hard-won constraint) |
| 0.5 | `db/repo/` — actually *use* the SQLAlchemy models: async session factory, `PlayerRepo` (create/lookup/auth), `StatsRepo`, `SessionRepo`. Argon2 password hashing | ZHA `modules/utils/db.py` column registry = the field checklist |
| 0.6 | Test harness: pytest fixtures for an in-process server + scripted client, so every later phase has an end-to-end test path | — |

**Exit test:** `pytest` spins a server, a scripted client registers, logs in against Postgres,
moves, and receives a msgpack `state_delta`. No audio yet.

### Phase 1 — Playable vertical slice ← **first delivery**

The goal: a blind player can launch the client, log in, walk around one map, hear the world,
shoot another player, die, and respawn — all eyes-free.

| # | Task | Donor |
|---|---|---|
| 1.1 | **Map format + parser.** Adopt ZHA's `.map` directive syntax (documented in its `AGENTS.md` §4B) as Iron Front's format; write a clean typed parser producing a `MapData` with a uniform spatial grid. Support in v1: `mapname`, `maxx/y/z`, `platform` (incl. `wall*` colliders), `staircase`, `zone`, `amb`, `src`, `door`, `sign` | ZHA `utils/map.py` + `server/modules/utils/map.py`; cross-check CoD `map.py` |
| 1.2 | Author `content/maps/proving_ground.map` — small, deliberately varied: 2 surface types, one building with walls, one ambience zone, two spawn points | ZHA `server/maps/main.map` as the model |
| 1.3 | **World sim.** Extend `Entity` to `x,y,z,facing,pitch,hp,state`; movement with surface/wall collision, stairs, falling, jump; footstep events tagged with tiletype; server-side speed/rate sanity checks (README §10 anti-cheat) | ZHA `entities/player.py` (behaviour only — do not port its shape) |
| 1.4 | **Interest management from day one.** Grid-bucket query → per-client visible set; `state_delta` carries only in-range entities. Non-negotiable per README §4: it's an accessibility requirement, not an optimisation | ZHA map grid (`GRID_SIZE=10`) as the starting bucket size |
| 1.5 | **Combat.** `combat/weapon.py` — hitscan behaviour class first, driven by JSON config (adopt ZHA's field names verbatim so its 28 weapon files are importable as test data); spread, falloff, mag/reload, ammo. Damage → death → respawn at a spawn point | ZHA `entities/weapon.py` + `server/data/weapons/*.json` |
| 1.6 | **Audio engine.** `client/audio/engine.py` — port `fmod_audio.py`: init at 48 kHz stereo with HRTF binaural, channel groups per README §6 category (movement / combat / ambience / UI / voice), rolloff curves per category, sound cache | ZHA `audio/fmod_audio.py` |
| 1.7 | **Sound pool + positioning** on top of the engine: pooled 3D emitters, ambience zones, moving sources | ZHA `audio/sound_pool.py`, `sound_positioning.py`, `source.py`, `utils/moving_sound_client_handler.py` |
| 1.8 | **Speech layer.** `client/speech/tts.py` over **Prism** (`prismatoid`) with interrupt/queue policy; `announce` messages routed by priority so combat callouts pre-empt ambient chatter. Done: verified against live NVDA on Windows | ZHA `audio/speech.py` (interrupt/queue policy shape only -- backend is Prism, not SRAL) |
| 1.9 | **wx client shell.** Login/settings/server-browser menus as native wx (free screen-reader semantics), plus the spoken in-game menu system and accessible text entry | ZHA `ui/menu_system.py`, `ui/input.py`, `utils/virtualizer.py`; CoD `slider.py` for settings |
| 1.10 | **Keymap + input loop.** Fully remappable bindings, keyboard-only combat with angle-snap turning and lock-on assist (README §6 — no mouse aiming) | ZHA `ui/input.py`, `ui/key_hold.py`, `ui/joystick.py` |
| 1.11 | **"Where am I" + radar probe** hotkeys: speak coordinates/zone/facing on demand; ray-probe that sonifies the nearest wall along facing | CoD `radar.py`; ZHA `zone:...:trackable` map directive |
| 1.12 | Secure transport: NaCl handshake + per-session box over the framed connection. **Generate fresh keys** — do not reuse any key from the reference tree. **Done:** `common/crypto.py`'s handshake runs as the mandatory default transport on both server and client (`server/main.py`, `client/ui/shell.py`, `client/game/session.py`) — every message, including register/login, is encrypted; verified via the e2e suite and live against a real running server | ZHA `net/network.py` `SecurePeer` |
| 1.13 | **Pulled forward from Phase 4.6.** Chat: global (language-channeled — a message on one channel is only heard by players on that same channel), map-proximity (100m), and private messages (`/pm`/`/r` commands in the global box); plus `F1`/`F2`/`F3` online-players/uptime/ping status queries | ZHA `modules/net/zh_net_chat.py` |

**Exit test:** two clients on one map, eyes-free, one kills the other, the loser respawns,
and stats land in Postgres. Playtested with the screen reader on and the monitor off.
**Done** — verified both by an automated e2e test over a real encrypted socket
(`tests/server/test_combat_e2e.py`) and live on Windows with a real screen reader.

### Phase 2 — Content pipeline

| # | Task | Donor |
|---|---|---|
| 2.1 | **Done.** `server/content/loader.py` — `ContentRegistry` loads/validates `content/weapons/*.json`, indexes maps (parsed lazily + cached), and supports `reload()` for Phase 6.5 hot-reload (a failed reload leaves live content intact). Validation rejects unknown keys (a typo'd `mag_sizee` would otherwise silently mean infinite ammo), wrong types (bool-as-number included), and out-of-range stats, reporting every problem at once. Schema extended past the Phase 1 subset: `thrown` is a nested throw-stats object, `display_name` (ZHA alias `weapon_key`) is supported. Server loads through it at startup; `IRON_FRONT_WEAPON_PATH` is replaced by `IRON_FRONT_CONTENT_DIR` + `IRON_FRONT_DEFAULT_WEAPON`. Vehicles/ranks/loadouts/loot join the registry as those systems land | ZHA `modules/utils/data_loader.py` + `server/data/` layout |
| 2.2 | **Done.** `combat/behavior.py` names the five classes and selects one per config (explicit `behavior` field, inferred for ZHA-era files that predate it); `combat/projectile.py` simulates travelling weapons (substepped so a fast rocket can't tunnel through a wall, fuses that keep ticking where a grenade lands, ZHA `speedtime` converted to units/second for thrown weapons) and placed ones (arm delay, proximity trigger, owner immunity, optional lifetime); `combat/damage.py` gained blast falloff with wall occlusion. Server dispatches fire/throw by class, ticks both sims, and routes every kill through one `_apply_hit` so stats/kill-feed can't drift between hitscan and blast. Interest filtering now handles position-anchored events -- an explosion is heard even when its thrower is out of range. Schema adds `behavior`, `projectile_speed`, `blast_radius`, `fuse_time`, `arm_time`, `trigger_radius`, `lifetime`. Content: knife (melee + throw), M67 frag, RPG7, claymore | ZHA `entities/{weapon,grenade,mine,timebomb}.py`; CoD `explosives.py`, `trap.py` |
| 2.3 | **Done (26 of 30 entries).** Full §7b roster authored as config — 3 pistols, 3 SMGs, 4 ARs, 3 shotguns, 2 LMGs, 2 marksman, 2 heavy, 3 melee, 2 throwables, 1 deployable — each with `category` (new schema field per §7), `display_name`, stats baselined on ZHA's roster, and fire/reload/empty/throw/explode sounds mapped to real assets. **Not a pure data task after all:** reload was unimplemented (keybind bound to `r`, no intent sent, no server handler), so every magazine-fed weapon ran dry permanently; wiring it end-to-end came first — see 2.3a. 134 roster tests guard the invariants (every weapon named/categorized, magazines can reload, each behavior class has its required sounds, no two weapons in one category share a fire sound) | ZHA weapon JSONs as stat baselines |
| 2.3a | **Done.** Reload end-to-end: `reload` intent, server handler + completion tick, and the three cues a player can only get by ear — dry-fire `weapon_empty` (silence is indistinguishable from a weapon that just isn't firing), own reload start/finish spoken, and *other* players' reloads positional (says where they are and that they're briefly harmless). Cooldown stays silent since it self-corrects | — |
| 2.3b | **Done — §7b roster complete at 30/30.** Deployables gained a `deployable_kind`: *mine* detonates on proximity, *cover* is inert geometry blocking shots **and** blasts, *resupply* refills a magazine via a new `interact` intent (`f`) and is consumed by use. Flash-stun applies a timed `stunned_until` gating combat intents while leaving movement and chat alone. Smoke (`common/smoke.py`) occludes by how much of the listener→source path crosses a cloud, applied through FMOD's own 3D occlusion. Its design constraints are tested, not just documented: occlusion is **capped below total** (hearing is the whole interface, so smoke degrades certainty and never removes signal), symmetric (cover costs you as much as it gives), path-based (a cloud you walked around does nothing), and non-stacking. Reverb occlusion stays at zero — damping the tail makes a room sound *smaller*, misleading when room size is a navigation cue. **Unverified on real hardware:** the FMOD `set_3d_occlusion` call itself needs a live listen | CoD `trap.py`, `shipment.py`; ZHA `entities/mine.py` |
| 2.4 | **Done.** Vehicles: movement profiles (ground/water/air), seats, mounted weapons reusing the weapon system | ZHA `entities/motor.py`, `bike.py` |
| 2.5 | **Done.** §7c air roster: `voss_attack_helicopter` (hover-capable, turreted gunner seat) and `ostmark_attack_jet` (fixed-wing, fixed-forward M2HB for strafing runs), both `terrain: air` configs with `min/max_altitude` + `climb_rate` validated in the 2.1 loader. The fixed-wing model: an airborne wing always advances at cruise speed in the per-tick `VehicleSim.step()` — a jet passes whether you react or not, which is what makes a flyby a *timing problem you can hear* rather than a turret you hold a key for. Landing = descending through the wheels-off line (snap to surface, no hover band below it); `took_off`/`landed` events are spoken to the occupants. Audio: new `SoundCategory.VEHICLE` bus with a 250-unit rolloff (engine noise must carry far beyond footstep range — the distant turbine IS the awareness cue), and per-channel + listener **velocity feeds FMOD's doppler** (estimated from StateDelta displacement, since the wire carries position only) so a flyby rises in pitch as it closes and falls as it passes. Climb/descend on held PageUp/PageDown folded into the existing move intent as `dz`. Tuning note: speeds are set for the current 1u≈1m maps (see §6); a dedicated large air map is content work once the map-scale question has a final answer, no schema change needed. **Unverified on real hardware:** the doppler itself needs a live FMOD listen | — |
| 2.6 | **Done.** `tools/validate_content.py` checks every referenced sound file exists in `sounds/`, every weapon has the sounds its behavior class needs (explosive needs `explode`, deployable needs `deploy`+`explode`, throwable needs `throw`), and every map's walkable surfaces and ambience files resolve. Weapon configs are validated through the 2.1 registry in the same pass. Exit code 1 on any problem, so it drops straight into CI and pre-pack; 12 tests cover the negative cases, since a validator that only passes on good content is worthless | ZHA `utils/packchecker.py`, `audio/sound_len_checker.py` |
| 2.7 | **Done.** `common/soundpack.py` + `tools/pack_sounds.py`/`unpack_sounds.py`: the `IFP1` container — encrypted index *and* bodies, per-entry crc32, random-access keystream so FMOD's mid-file buffered reads cost two seeks and one hash, not a sequential decrypt. The client attaches `client/audio/pack_file_system.py` through FMOD's own `set_file_system` callbacks and plays `ifp://<entry>` straight out of the archive — never unpacked to disk — while non-pack paths fall through to the raw `sounds/` dir unchanged (dev boxes). The validator gained `--pack` mode (validate mappings against the archive), and the packer refuses to run without a key from the CLI/env — never the source tree, the exact mistake ZHA's packer made. Keystream-XOR chosen over AES (§6 decision below). **Unverified on real hardware:** the FMOD callback signatures (pyfmodex `FILE_*` prototypes, vendored 2.3.14 header) need a live load; the routing logic underneath is fully tested | ZHA `utils/pack_file.py`, `pack_sounds.py`, `unpack_sounds.py` |
| 2.8 | **Superseded — the asset library doesn't follow a constructible convention.** Its real names are `fraggrenadeexplode.ogg`, `rocket_57mm_weap_fire1.wav`, `concrete14step3.ogg`. Rather than mass-renaming 5,300 files, `content/sounds/*.json` maps event key -> list of real filenames (multiple candidates per key, picked at random so a repeated action doesn't machine-gun one waveform), with a `_default` entry so a new weapon is audible rather than silent. 2.6 enforces the mapping instead of the packer enforcing names | README §6 |

**Exit test:** adding a weapon means adding one JSON file and its sounds — zero code changes,
validator green, weapon usable in game.

### Phase 3 — Scale-out

| # | Task | Donor |
|---|---|---|
| 3.1 | **Done.** Gateway: `server/gateway.py` accepts TCP, runs the exact single-process handshake/auth (login/register/appeal, ban gate), then relays decrypted intents to the owning worker and encrypts what comes back — the client socket never moves. `serve_cluster`/`python -m iron_front.server.cluster` wires hub+gateway+N workers in one process over the real map extents; splitting to real processes later is moving these classes, not rewriting them | README §3 (no donor — ZHA is single-process) |
| 3.2 | **Done.** Zone workers: `server/worker.py` wraps a full `Server` per region (start_ticking() split from the TCP accept loop), attaches/handoffs players over its `worker:zoneN` topic with per-entity QueuedConnection relays keyed by player id (entity ids change at every handoff, the socket doesn't). Each worker gets its own asyncpg-backed session paths; in the in-process deployment workers share the hub loop, and uvloop remains an optional drop-in for the split deployment. Boundary scan skips sessions still mid-`_open_session` — the spawn point isn't the player yet, and handing them back would bounce them across the seam | — |
| 3.3 | **Done.** Seamless handoff: the owner worker serializes exact position/facing/hp, publishes `handoff_in` to the neighbor, tears the local session down; the receiver `_open_session`s at the exact position (no respawn screen, no teleport announce). Wire-level test (`test_cluster_e2e.py`) walks a bot through the real handshake across the seam and asserts deltas never gap | — |
| 3.4 | **Done.** Inter-worker bus: `common/ipc.py` — an in-house asyncio TCP hub, 4-byte-length + msgpack, topic fan-out with sender exclusion (`worker:<name>`, `zone:<region>`, `chat:global`). Chosen over Redis/ZMQ deliberately: no new deployment dependency for a single-host cluster, and the wire is the same length-prefix shape the game already speaks. Global chat routes through `chat:global` (deliver locally AND publish; no echo loops because the hub excludes the sender) — tested with the real cross-seam flow | — |
| 3.5 | **Done.** Batched deltas: signature-based idle suppression ((x,y,z,facing,hp,state) per entity + section sigs for vehicles/smoke/loot), 48-entity nearest-first cap with deferred-slot poisoning, ≥1s heartbeat full refresh, self+squad exempt; client merges partials and honors `removed` | ZHA moving-sound handlers show the per-client shaping pattern |
| 3.6 | **Done.** `tools/loadtest.py`: headless bot crowd over the real wire (NaCl handshake, login via the explicit `IRON_FRONT_LOADTEST_AUTH=1` synthetic-session gate, continuous movement; a configurable fraction are crossers that march across every seam). Client-observed metrics (welcome rate, delta cadence, worst silence gap = the "crossing unnoticed" criterion, survival) with PASS/FAIL against targets. A 200-bot smoke on the dev sandbox held 200/200 with the tick inside budget; the ceiling per real core is a build-box measurement (the sandbox runs the whole cluster and the crowd on one core) | ZHA `modules/utils/performance_monitor.py` |

**Exit test:** 200 bots sustained in-process with tick in budget and boundary crossings
delta-silent (automated); 1000+ CCU on N real cores is the build-box run of the same two
commands the README §3a runbook records.

### Phase 4 — Progression & social

Pulled forward from CoD, since these are what make a persistent world worth returning to.

| # | Task | Donor |
|---|---|---|
| 4.1 | **Done.** Ranks/score/currency, persisted: `content/ranks.json` (11-rung ladder + `kill_xp`, validated by the 2.1 loader — ordering, zero-based bottom rung, duplicate names all caught at load), `common/ranks.py` (pure threshold math shared server/client), `player_stats.xp` column + migration `0002`, and `StatsRepo.add_xp`/`top_by_kills`. Kills award XP; crossing a threshold speaks **"Promoted to X."** to the killer only (a personal Announce, not a world event — nobody else needs their grind recited at them, and multi-rung crossings announce the landing rank once). Per-connection stat caches seeded from Postgres at login keep the hotkeys off the DB mid-fight: **F7 stats** ("7 kills, 2 deaths. 1,400 XP. Rank: Private. 100 XP to Corporal.") and **F8 leaderboard** (top 5 by kills; a down DB answers with a spoken "unavailable", never silence). XP is deliberately score-shaped — it only goes up, so a death streak can't demote anyone; standing is what k/d is for | ZHA `data/ranks/ranks.json` |
| 4.2 | **Done.** Loadouts + inventory + loot, all three donor-shaped and inventory-economy-linked: `content/loadouts.json` (named presets — §6's decision held: the roster stays open, a loadout is a quick-switch kit, not a store; the `default` preset is the spawn outfit, validated with the same strictness as everything else in the 2.1 loader, guns can't be counted items); `server/inventory.py` (per-entity consumable counts for throwables + deployables only — ZHA counted potions and grenades, never rifles, and that split keeps the spoken readout readable; counts refuse to go negative so a refused spend is spoken, never clamped); `content/loot.json` + `server/loot.py` (interval world drops of consumables near spawn points — a spawn point is by construction standable, which kills ZHA's "loot in a wall" bug class; piles are StateDelta state within interest range, picked up with the existing interact key). Firing/placing a consumable spends one and running dry speaks ("No Ostmark M67 Frag left.", plus the weapon_empty sound — running out must *sound* like running out). Client: **L** opens a loadout menu (arrow-browse, Enter applies — spawn kit re-equips, respawn reseeds), **I** speaks what you carry ("Carrying: Ostmark M67 Frag x2."), and a pile first entering footstep range speaks once ("Supplies nearby: …") without machine-gunning at 20 Hz | ZHA `data/npc/loadouts.json`, `data/items/loot_table.json`, `utils/inventory.py` |
| 4.3 | **Done.** Squads ported from the CoD donor's shape (members/leader/invites/kick, max 6) minus its globals, tokens, rights lists and timer plumbing: `server/squads.py` is a pure `SquadManager` with injected name lookup, succession = earliest remaining member in join order, last out disbands. Server wires it at intent kind `squad` (`/sq create\\|invite\\|kick\\|leave\\|disband` client-side); leader-only invite/kick, spoken errors verbatim ("The squad is full.", "Not your squad."). **J** reads the roster with clock-hour callouts ("bob, 12 o'clock, 20 meters" — `common/rotation.clock_position`), **K** opens a squad-chat compose box, invites arrive as speech with "Press Y to accept or N to decline." Squad mates are always interest-tracked (visible at any range on the minimap) but audio attenuation is unchanged; disconnect removes the player and announces departure while the name still resolves. Kill-friendliness is NOT gated — squads are coordination, not factions | CoD `server/teams.py` |
| 4.4 | **Done.** Skill tree, rebuilt from the CoD donor's per-name `if`-wall (which had data but no purchase flow, cooldowns or effect application anywhere in the tree): the catalog is data — `content/skills.json`, loader-validated (cost-per-level arrays must match `max_level`, `unlock_rank` must name a rung on 4.1's ladder, reduction magnitudes clamped below 1 so a skill can't invert the mechanic it serves). Points are **derived from 4.1's XP** (`1 per 500`) minus what you bought, so XP stays monotonic — a purchase can never demote you — while the budget still tightens; purchases persist to `player_skills` (migration `0003`) and are refused, not cached, when the DB is down. Five skills ship spanning both shapes: passives (Steady Aim → spread cone, Quick Reload → reload time, Sprint Endurance → sprint budget, Grenade Knowledge → +spawn-kit throwables) and one active (Sprint Burst: +50% sprint 10s, 60s cooldown, server-side timers). Effects plug into the existing math only — spread replaces the config for one hitscan resolve, reload passes a multiplier into `start_reload`, sprint widens only `apply_move`'s sprint budget (never the walk cap). Client: **Z** opens the menu from the server's snapshot announce (browse/buy with arrows+Enter; Enter activates an owned active), every state change spoken | CoD `server/skills.py` |
| 4.5 | **Done.** Weapon attachments, the CoD donor's ABC-with-nine-subclasses rebuilt as data: `content/attachments.json` (loader-validated — effects limited to the five the server can actually apply, multiplier bounds enforced so nothing inverts, weapon allowlists cross-checked against the roster; the choke tube fits exactly two shotguns, everything else by category). Crafting costs are paid in **skill points** — 4.4's budget, with attachment spend subtracted by the same `_skill_points`, so the two systems can't double-spend — persisted as `"<attachment>@<weapon_id>"` rows in the long-modelled, never-queried `inventory` table (it finally has a job). Effects apply in one place (`_effective_config`), and every equip path — spawn kit, loadout switch, manual switch — builds its `WeaponState` through it, so state and cache can't disagree; pairings are account property and re-apply when you come back to a weapon. Suppressor is the interesting one: it stamps `silenced` on the `shot_fired` event, and the server culls the event's broadcast beyond 15 units while the client mirrors the rule for overlapping interest — for an audio-first game, culling the sound IS culling the knowledge. Client: **O** opens the attachment menu for the current weapon (arrows browse, Enter attaches, doesn't-fit/already-owned answered locally without a round trip) | CoD `server/weapon_attachment.py` |
| 4.6 | **Done.** Chat channels + per-channel verbosity. The routing itself already existed (1.13's global/language-channeled + map-proximity + private, 4.3's squad) and every announce has carried its `scope` since — which turned out to be the scaffolding this task needed. What's new: **per-channel verbosity** (README §6's "separate toggles" made real) — `common/chat.ChatVerbosity` gates what gets *spoken* per stream (global/map/squad/private + the kill feed), **F9** opens the settings menu, toggles persist best-effort to a JSON file (`IRON_FRONT_CHAT_SETTINGS`, defaults under `~/.iron_front`) whose loss is never fatal. Muting a chat stream kills speech *and* its cue sound; muting the kill feed hides only *other people's* deaths — your own death and your own kills always speak. Plus the two chat-hygiene rules ported from ZHA's 1,520-line chat router (the rest of which is admin commands — Phase 5's problem): a 1-second per-sender rate limit ("Wait one second before chatting again.") and a 300-character cap — ZHA allowed 2,000, but a 2,000-character message read aloud is a denial-of-service attack on the listener | ZHA `modules/net/zh_net_chat.py` |
| 4.7 | **Done.** i18n scaffolding, wired before the string count explodes: `common/i18n.py` ports ZHA's `.lng` format — one file per language of `source=translation` lines, exact match case-insensitive on the source, plus the third-field `substr` rule so templated server strings ("bob, 12 o'clock, 20 meters") get their fragments translated without the server learning about languages. The architecture decision is the port's important part: translation happens **client-side at the `_speak` choke point**, so the client's own UI strings and every server Announce go through one table and the server stays language-blind (README's prism-and-screen-reader stack speaks whatever the table says). English is the identity — a missing entry speaks English, so partial translations degrade gracefully instead of going silent; `IRON_FRONT_LANG=<name>` picks `content/lang/<name>.lng` and a missing/broken file is a warning, never a broken HUD. Two donor pieces deliberately not ported: the Google Translate fallback (an online dependency in an offline game) and the .lng encryption (a language file has no threat model worth hiding; where ZHA aborted the whole table on the first malformed line — one typo silencing an entire language — this loader reports the line and keeps the rest). Actual translations are content work for native speakers; what ships today is the format, the lookup, the selection env var, and `content/lang/English.lng` documenting all three | ZHA `utils/translation.py`, `lang/*.lng` |

### Phase 5 — Staff system (README §8a) — before any real playerbase

| # | Task | Donor |
|---|---|---|
| 5.1 | **Done.** roles table + 13 permission flags + per-user overrides, live-applied. **Granular role/permission model** in Postgres: roles table, permission flags, per-user overrides. This is a genuine *upgrade* over both references — ZHA uses flat `developer`/`hidden` booleans in a player row | new; ZHA `modules/core/zh_auth.py` for the ban/compban flows |
| 5.2 | **Done.** kick/warn/timed mute/freeze/temp+perm ban with confirm. Moderation actions: kick, timed mute, warn, temp/perm ban, freeze, hardware-ID ban escalation | ZHA `modules/core/compban.py`, `zh_auth.py` |
| 5.3 | **Done.** staff_actions audit, mandatory reasons, refusal on write failure. Mandatory-reason audit log into `staff_actions` (already modelled) | README §8a |
| 5.4 | **Done.** spectate borrows the target's interest view. Audio-accessible spectate: follow a player's audio perspective, or an omniscient staff mix | ZHA spectate paths in `zh_net_gameplay_*` |
| 5.5 | **Done.** invisible, goto/bring, staff chat channel. Invisible staff mode, teleport-to/bring, staff-only chat channel | ZHA `hidden` flag + chat channels |
| 5.6 | **Done.** player reports with chat/kill context, 30s rate limit. Player report queue with auto-attached recent context (last N kills/deaths/chat lines) | ZHA `ui/ticket_dialogs.py`, `net/telegram_ticket.py`, `server/tickets.dat` |
| 5.7 | **Done.** pre-auth appeals + Admin+ review, ban gate at login. Ban appeals table + Admin+ review flow; rate-limits and confirmations on destructive actions | README §8a |

### Phase 6 — Live-ops (README §8b)

| # | Task | Donor |
|---|---|---|
| 6.1 | **Done.** Narrated client updater. | Client updater: version check, delta download, apply, relaunch — **every step narrated via TTS** | ZHA `net/updater.py`, `utils/downloader.py` |
| 6.2 | **Done.** Ed25519-signed manifest, pinned key, post-download checksum. | Signed release manifest (version, checksum, changelog) verified before applying | ZHA `utils/sign.py`, `utils/security.py` |
| 6.3 | **Done.** Signed-manifest server updater; owner-triggered restart action. | Server updater with rolling per-zone-worker restart | — |
| 6.4 | **Done.** Signed soundmanifest; archive validated before the atomic swap. | Sound-archive live update: repack + reship through the same channel, validator run automatically | ZHA `pack_sounds.py` + `sndversion.txt` scheme |
| 6.5 | **Done, then re-platformed (2026-09-16).** Originally a wx editor riding the game's own wire protocol; replaced with `server/web_admin.py`, a small aiohttp app the server hosts directly (`IRON_FRONT_ADMIN_HOST`/`PORT`, default `127.0.0.1:8766`) -- publishing content isn't a player-facing protocol concern, and a browser-based tool needs no client build/wx at all. Same validate → audit → atomic write → hot-reload-with-rollback sequence, same `content_publish` permission gate, now over a plain login form (`PlayerRepo.authenticate` + the same OWNER_USERNAMES/DB-role resolution) instead of the game's NaCl handshake. | wx weapon editor: stats, behaviour class, sound-key picker searching the live `sounds.dat` index, sandbox test-fire, validate, publish (hot-reload or staged), versioned into the audit log | ZHA `modules/net/zh_net_data_editor.py`, `dev_tool.py` |
| 6.6 | **Done, same re-platform as 6.5.** Vehicle editing lives in the same `web_admin.py` app (`/api/vehicles/...`), same validate/publish/rollback shape, roster-checked mounted weapon. | Vehicle editor on the same pattern, incl. seat layout + mounted-weapon assignment | as above |
| 6.7 | **Done.** wx dashboard polling ops intents over the staff protocol — no second port. | Ops dashboard: live metrics, player list, remote console | ZHA `server/dashboard/app.py` |

### Phase 7 — Packaging

**Done.** `tools/build_client.py` orchestrates the whole pipeline (ZHA `build_pc.py`'s
shape, minus its hardcoded-secrets lesson): content validation gates the build, `sounds.dat`
packing (`IRON_FRONT_PACK_KEY`, dev builds warned), Nuitka `--onefile` compile with
`content/` + `sounds.dat` + the FMOD DLLs (`third_party/` — the plan's "FMOD only, Prism
ships as pip" rule) riding along as data files, staging into `dist/client/` with sha256
summaries, an NSIS installer script (generated always, compiled when the build box has
makensis — otherwise the staged folder is the portable install), `--sign` handoff to
6.2's Ed25519 manifest. FMOD attribution ships twice per the license: `ATTRIBUTION.txt`
staged in every build and a spoken splash at client startup (`IRON_FRONT_NO_SPLASH`
skips for dev runs).

### Phase 8 — Accessibility polish

**Done.** Per-category verbosity toggles bound to FMOD buses: `AudioVerbosity` (same
never-fatal persistence contract as the chat toggles) edited through an F12 spoken menu
(browse category, left/right ±10%, Enter mutes/restores, Escape saves — every change
spoken), applied straight to the engine's channel groups. Full remapping UI: F11 spoken
browser (browse action → Enter → press replacement; conflicts named and refused without
losing the modal; keys the client can't name rejected aloud), `KeyMap.save/load`
persistence, and the key vocabulary widened to the ordinary letters/punctuation so
remapping offers real choices. Screen-reader-friendly onboarding: `TutorialCoach` (F10)
— six steps that advance on the events the game already produces (move/turn intents,
where-am-i, probe, fire, sent chat), persist mid-tutorial, and stay quiet once done.
Optional `visual_hud` for sighted players (`IRON_FRONT_VISUAL_HUD=1`, second window,
pure-geometry core, degrades to off on any failure). Structured playtesting protocol:
`PLAYTESTING.md` — the one exit item that needs humans (3 unassisted testers, tutorial
completed unaided, menus recoverable without observer help) and is deliberately left
unchecked until those sessions happen.

---

## 5. Porting rules

1. **Port behaviour, not structure.** No dual-binder namespace merging, no `import globals as g`,
   no 100 KB modules. State is passed or injected; imports are explicit.
2. **Type everything new.** `from __future__ import annotations`, ruff clean at line-length 100.
3. **Server authoritative, always.** A ported client-side behaviour that decided a hit or a
   position gets re-homed to the server.
4. **Each ported module lands with tests.** Especially rotation/collision/damage math — these
   are the pieces every later system trusts.
5. **Every mechanic is data-driven if it will ever have a second instance** (weapons, vehicles,
   ranks, loadouts, roles, surfaces).
6. **Accessibility is an exit criterion, not a phase.** A feature that ships without its audio
   and speech representation is not shipped.
7. **Reference tree stays read-only.** `references/` is never imported at runtime and never
   edited; code moves by deliberate rewrite into `src/iron_front/`.

## 6. Open questions (blocking the phase they touch)

- **Target concurrent player count** — 2,000? 5,000? Sets worker count and grid sizing. Needed
  before Phase 3.
- **Progression gating** — is the full roster available immediately, or unlocked by rank?
  Shapes `inventory` usage and Phase 4.1/4.2.
- ~~**Map scale/coordinate units**~~ — **Decided (2026-09-12, with Phase 2.5):** keep ZHA's
  convention — 1 unit ≈ 1 metre, compass degrees, z up. Aircraft speeds are tuned to be
  *controllable* on current-scale maps in Tier 1; a dedicated large air-operations map is pure
  content work later (a bigger `.map` needs no schema or vehicle-model change, which is the
  point of keeping the model scale-free).
- ~~**Sound archive obfuscation**~~ — **Decided (2026-09-12, with Phase 2.7):** keyed
  keystream-XOR (sha256 counter blocks), not AES. Not a strength argument — a threat-model one:
  these are our own sounds, the goal is casual-unextractable + single-file distribution, and the
  audio read path needs small random-access decrypts (FMOD buffers a few KB at a time, per
  playing sound), where AES-per-block latency buys nothing. Per-entry crc32 is what actually
  catches corruption/wrong-key damage.
- **NPCs/bots in the persistent world?** ZHA has a large `npc.py` and bot spawner; the README
  doesn't mention them. If yes, that's a Phase 4-sized addition.

## 7. Risks

| Risk | Mitigation |
|---|---|
| **A private key from the reference tree is now in a public repo** — `references/zero_hour_assault_src/server/server.private.key` was committed in `64a27bc` and pushed. If ZHA's live server still uses it, rotate it, and consider purging the blob from history | Rotate now; generate fresh keys for Iron Front (Phase 1.12) |
| FMOD licensing above the indie revenue threshold | Verify current terms before any paid release; keep attribution splash (Phase 7) |
| Porting drags because ZHA modules are huge and globals-coupled | Port by *behaviour slice* (one system at a time, tests first), never by file copy |
| Audio realism for fixed-wing aircraft is genuinely hard eyes-free | Prototype in Phase 2.5 with real screen-reader playtesters before committing to the roster entry |
| Python per-worker throughput ceiling | Phase 3.6 load test *before* Phase 4's content breadth balloons the surface area |
| Reference tree adds ~2,700 files to greps and tooling | Exclude `references/` in ruff/pytest config and search defaults |

## 8. Immediate next actions

Status as of 2026-09-12: **Phases 0, 1, 2 complete; Phase 4.1 (ranks/XP/
stats) complete.** The content pipeline is closed out (31 weapons, 6
vehicles incl. air, rank ladder); progression has a persisted spine and
two spoken hotkeys. Both former §6 blockers under Phase 2 are decided and
recorded.

Two items carry live-verification debt (same status as 2.3b's occlusion call
at the time): the FMOD doppler path (2.5) and the `set_file_system` callback
signatures against the vendored 2.3.14 DLL (2.7) — both need a real Windows
box with the sound library; everything underneath them is unit-tested.

Phase 4 is complete (4.1–4.7). Next up (in plan order): Phase 5 — the
staff system, before any real playerbase. Phase 3 scale-out stays blocked
on the target-player-count question, and the leaked ZHA server key is
still only worth rotating if it's ever live anywhere (§7).
