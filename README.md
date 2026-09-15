# Central Combat Simulator — Project Plan

## 1. Overview

A persistent, single-server, massively-multiplayer combat simulator. No match/round
structure — players join a shared, always-on world, fight, respawn, and leave on
their own schedule. Large weapon and vehicle rosters. Built from the ground up to
be **fully screen-reader accessible**, targeting blind and low-vision players as a
first-class audience, not a retrofit.

**Stack** (per your steer):
- **Server**: Python 3, authoritative, single host but multi-process internally so
  it can scale to thousands of concurrent players (see §3/§4).
- **Client**: Python 3, `wxPython` for the UI shell (menus, lobby, settings, chat),
  `prism` for direct screen-reader speech/braille output where wx's
  native accessibility isn't enough or where you want tighter control (e.g. rapid
  combat callouts that shouldn't spam the screen reader's own queue). Compiled to a
  native binary with **Nuitka** for distribution. Desktop only — no web client.
- **Audio**: **FMOD** as the audio engine (3D positional audio, DSP/reverb,
  occlusion — see §6), fed from your sound-dir, packed into a single sealed asset
  archive (see §7a).
- **Persistence**: a real database, not in-memory (see §4a).
- **Networking**: custom lightweight protocol over TCP or WebSocket (see §5).

## 2. Design Pillars

1. **Audio-first, not audio-also.** Every piece of information a sighted player
   would get from the screen (who's near you, what direction, what weapon someone
   fired, health state, map layout) must have an audio or speech equivalent that's
   fast enough to use in real-time combat.
2. **Persistent shared world, not matches.** One continuous session per map. Players
   drop in/out. Death = respawn, not "return to lobby." State (score, kills,
   territory, economy — whatever you want) persists across a play session or longer.
3. **Scale**: "large amounts of players on one map" — needs interest management so
   the server and each client aren't processing/announcing everything happening
   everywhere at once.
4. **Depth via content, not mechanical complexity per item.** Lots of weapons and
   vehicles implies a data-driven content pipeline (stats in config files, not
   hardcoded per-weapon classes) so the roster can grow without rewriting the
   engine each time.

## 3. High-Level Architecture

To hit "thousands of players, one server, one seamless map" you need to shard the
simulation across CPU cores while keeping it feel like a single world to players —
a single Python process's event loop can't push thousands of players' worth of
combat ticks by itself.

```
                        ┌────────────────────────┐
                        │   Gateway Process        │
                        │  (accepts connections,    │
                        │   auth, routes to shard)  │
                        └───────────▲───────────────┘
                                    │
        ┌───────────────────────────┼───────────────────────────┐
        │                           │                           │
┌───────▼────────┐        ┌─────────▼────────┐        ┌─────────▼────────┐
│ Zone Worker 1    │        │ Zone Worker 2     │        │ Zone Worker N     │
│ (region A of map)│◄──IPC─►│ (region B of map) │◄──IPC─►│ (region C of map) │
│ Entity/Physics Sim│       │                    │        │                   │
│ Weapon/Vehicle Sim│       │                    │        │                   │
│ Interest Mgmt      │      │                    │        │                   │
└─────────┬─────────┘       └─────────┬──────────┘        └─────────┬─────────┘
          │                            │                             │
          └──────────────┬─────────────┴──────────────┬──────────────┘
                          │                             │
                   ┌──────▼──────┐              ┌───────▼───────┐
                   │  PostgreSQL   │              │  Live-Ops/Dev  │
                   │  (persistence)│              │  Control Chan. │
                   └───────────────┘              └────────────────┘
```

- **Gateway process**: single entry point, handles connection accept, auth/session
  validation, then hands each client off to whichever zone worker owns the map
  region the player is in.
- **Zone workers**: the map is partitioned into regions, each owned by one worker
  process (own core, own event loop — `asyncio` + `uvloop`). This is what actually
  gets you to thousands of concurrent players on one host: N cores each carrying a
  slice of the sim instead of one process carrying everyone.
- **Seamless handoff**: when a player crosses a region boundary, their session is
  handed from one zone worker to the next — invisible to the player, no loading
  screen, no "instance" framing (matters here since it must stay a single
  persistent world, not match-based, and not feel chopped into visible chunks).
- **Cross-zone events** (e.g. long-range vehicle weapons, radio chat, global staff
  spectate) go over an IPC/message bus between workers (e.g. a local ZeroMQ or
  Redis pub/sub channel) rather than every worker talking to every other worker
  directly.
- Start with a **single zone worker** in early development (simpler to build/debug)
  and don't add the gateway/sharding split until the load-testing milestone (§9)
  proves you actually need it — but design the zone-worker boundary in from day
  one so splitting later doesn't mean a rewrite.

Server is authoritative for all positions, hits, damage, and state — clients send
intent (move, fire, enter vehicle), server resolves and broadcasts deltas. This
matters doubly here: it also lets you keep the audio cues consistent and cheat-free,
which matters a lot for a game where players can't visually verify anything.

### 3a. Running the cluster and load-testing it

The topology above exists in code and can run in one process (dev default) or be
split across processes later by moving, not rewriting, the same classes:

```bash
# in-process cluster: one hub, one gateway, N zone workers over the real map
python -m iron_front.server.cluster --regions 4 --port 8765

# synthetic crowd over the real wire (NaCl handshake, login, movement):
#   - a fraction of bots are "crossers" that march across every region seam;
#     the exit criterion is that a crossing is invisible (no delta gap)
#   - with no database, set IRON_FRONT_LOADTEST_AUTH=1 on the server and log
#     in as lt-* (deterministic synthetic sessions, explicit opt-in only)
IRON_FRONT_LOADTEST_AUTH=1 python -m iron_front.server.cluster --regions 4
PYTHONPATH=src python tools/loadtest.py --port 8765 --players 1000 --seconds 120
```

`tools/loadtest.py` prints a summary (welcome rate, per-bot delta cadence, worst
silence gap, connection survival) and PASS/FAIL against the §9 load milestone.
The gateway is deliberately the single client-facing process; if a future run
shows gateway relay lag at ~1000+ CCU, the first shard point is per-gateway
relay topics (`worker:gateway:<shard>`), not a protocol change.

## 4. World & Scale Model

- **No matches.** One or more persistent zones (start with one map, design the zone
  system so more can be added later without a rewrite).
- **Interest management**: each client only receives state/audio-relevant events for
  entities within some radius (audio range) or explicitly "tracked" (e.g. squad
  mates). This is what lets "large amounts of players on one map" stay both
  server- and client-tractable, and also keeps the screen-reader/audio feed from
  becoming unusable noise — a sighted player can visually filter a crowded screen;
  a blind player can't filter a crowded audio feed the same way, so range-based
  culling is a gameplay requirement here, not just a perf optimization.
- **Spatial partitioning** on the server (grid or quadtree) to make interest
  queries and hit-resolution cheap as player count grows.
- **Respawn, not restart.** Death drops the player back in at a spawn point/zone;
  world state continues.

## 4a. Persistence (Database)

Score, kills/deaths, inventory/unlocks, currency (if any), staff actions, and ban
records all need to survive server restarts.

- **Recommendation: PostgreSQL.** Even on a single server, Postgres gives you
  proper concurrent writes (many players updating stats simultaneously), row-level
  locking, and room to grow if you ever split services out later. SQLite is fine
  for a prototype but becomes a bottleneck fast once player count and write
  frequency go up (every kill, every death, every pickup is a write).
- **Split hot path from persisted state.** The live sim (positions, current HP,
  in-flight projectiles) stays in-memory on the server for speed; only durable
  facts (final stats, inventory changes, moderation actions, account data) hit the
  DB, batched/async so DB latency never blocks the sim tick.
- **Core tables (starting point)**: `players` (account, credentials/auth, join
  date), `player_stats` (kills, deaths, playtime, currency), `inventory`
  (owned weapons/vehicles/cosmetics per player), `staff_actions` (audit log —
  see §8a), `bans_mutes`, `sessions`.
- **Migrations**: use a migration tool (e.g. `alembic`) from day one so schema
  changes don't require hand-editing a live DB later.
- **Connection pooling** (e.g. `pgbouncer` or `asyncpg` pool) is required once
  you're at thousands of players — each zone worker (§3) holds its own pool rather
  than opening a connection per player action.

## 5. Networking Protocol

- Transport: WebSocket (simplifies client distribution, works if you ever want a
  web-adjacent tool) or raw TCP with a custom framed protocol (lower overhead,
  simpler for a wx desktop client). **Recommendation: TCP with length-prefixed
  msgpack or JSON messages** — msgpack for bandwidth once player counts are large.
- Message categories:
  - `intent` (client→server): move, aim/turn, fire, reload, switch weapon,
    enter/exit vehicle, use item, chat.
  - `state_delta` (server→client): entity spawned/moved/despawned, damage events,
    audio-trigger events (explicit "play this sound at this relative position"
    rather than making the client infer it).
  - `announce` (server→client): speech-priority events for prism —
    kill feed, objective changes, low-health warnings — separated from ambient
    audio so the client can decide what interrupts speech vs. what's just a sound.
- Tick rate: server sim tick (e.g. 20-30Hz) decoupled from network send rate
  (can throttle/batch deltas per client based on interest management).

## 6. Accessibility Architecture (core, not bolt-on)

- **wxPython** handles all menus, settings, inventory, map/lobby browsing — using
  native wx widgets so the OS screen reader (NVDA/JAWS/VoiceOver/Narrator) gets
  proper accessible names/roles for free.
- **prism** handles in-combat, low-latency speech that needs to bypass
  normal UI focus/announcement behavior — e.g., "enemy east, 15 meters," "reloading,"
  "vehicle destroyed" — fired directly rather than routed through a UI control's
  accessible name, since combat cues need to interrupt/queue predictably and fast.
- **Positional/spatial audio via FMOD** as the primary "vision" substitute: FMOD's
  3D sound engine (distance attenuation, panning, and its built-in HRTF/binaural
  spatializer) drives direction and distance perception for gunfire, footsteps,
  vehicles, and objectives. This is as important as the weapon roster — budget
  real design time for it. See §6a for integration detail.
- **Configurable verbosity**: separate toggles for movement audio, chat announce,
  kill feed speech, radar/proximity ticks — different players will want different
  amounts of auto-speech vs. on-demand (e.g. a "where am I" hotkey).
- **All keybinds remappable**, and combat should be fully playable via keyboard only
  (no mouse-required aiming — auto-aim/lock-on or angle-snap turning, since precise
  mouse aiming isn't accessible).
- **Sound design pipeline**: once your sound dir is ready, establish a naming/tagging
  convention now (e.g. `weapon_<id>_fire.ogg`, `weapon_<id>_reload.ogg`,
  `vehicle_<id>_engine_loop.ogg`, `footstep_<surface>.ogg`) so the data-driven
  weapon/vehicle configs (see §7) can reference sounds by convention instead of
  hand-wiring each one.

## 6a. FMOD Integration

FMOD is the audio engine end-to-end — not just for spatial combat cues, but for
UI sounds, ambience, and vehicle audio too, so there's one consistent mixing/DSP
pipeline instead of stitching together multiple audio libraries.

- **Binding**: FMOD has no official Python bindings; use `pyfmodex` (ctypes
  wrapper over the FMOD Core API) or generate a thin ctypes/ffi layer directly
  against the FMOD C API if `pyfmodex` lags behind the FMOD version you target.
  Pin an FMOD version early and track it deliberately — don't float on "latest."
- **3D audio**: each entity that emits sound (player, weapon fire, vehicle,
  objective beacon) maps to an FMOD 3D sound instance with position updated per
  tick from server state; the listener is the local player's position/orientation.
  Use FMOD's distance-rolloff curves per sound category (footsteps roll off
  fast/short range, explosions/vehicles carry much further) so the audio range
  matches the interest-management radius in §4 — a sound shouldn't play for
  something the interest system already decided is out of range.
- **Mixing**: use FMOD's channel groups/busses to separate movement, combat,
  ambience, UI, and voice/staff-chat — this is what backs the per-category
  verbosity toggles in §6 (a toggle just mutes/adjusts a bus, not per-sound logic).
- **Occlusion/reverb**: FMOD's geometry API (or manual raycast-driven occlusion if
  full geometry integration is overkill for a text/audio-first world) for
  behind-cover muffling — reinforces the "audio is your map" design pillar (§2).
- **Loading from the packed archive**: FMOD supports custom file-system callbacks,
  so sounds load directly from the sealed `sounds.dat` (§7a) via FMOD's
  `FMOD_CREATESOUNDEXINFO` custom I/O rather than ever writing decoded files to
  disk — keeps the packing/obfuscation approach (§7a) intact under FMOD.
- **Licensing**: FMOD is free under its indie tier up to a revenue threshold
  (verify current terms/threshold directly on FMOD's site before shipping, since
  license terms and dollar figures change over time), and requires a paid license
  above that or for certain platforms/use cases. Budget for this once the project
  has real revenue, and keep the FMOD splash/attribution requirement in mind for
  the client's startup screen.

## 7. Content Pipeline (Weapons, Vehicles)

Data-driven so "lots and lots of weapons" is a content problem, not an engineering
one per item.

- Weapons defined in config (YAML/JSON), each entry declares: damage, fire rate,
  range/falloff, magazine size, reload time, projectile vs. hitscan, spread/recoil,
  sound keys (fire/reload/empty/switch), category (primary/secondary/heavy/etc.).
- A small number of **weapon behavior classes** (hitscan, projectile, explosive,
  melee, deployable) that config entries select and parameterize — avoid one bespoke
  class per weapon.
- Vehicles similarly: movement profile (ground/air/water), armor/HP, seats
  (driver/gunner/passenger), mounted weapon references (reuse the weapon system),
  sound keys (engine, movement, destruction).
- A content-validation script that checks every config entry's referenced sound
  keys actually exist in the sound dir — catches gaps before they're a runtime
  "silent gun" accessibility bug.

## 7a. Sound Archive Packing

Goal: ship the sound-dir as one sealed asset file instead of loose `.ogg`/`.wav`
files a player could just browse and copy.

- Build a packer script: walks the sound dir, writes a single `.dat` containing a
  header/index (offset + length + logical key per asset, e.g.
  `weapon_ak_fire.ogg`) followed by the concatenated asset bytes.
- Add a light obfuscation layer (e.g. XOR with a keyed stream, or AES if you want
  something stronger) over each entry so the bytes aren't directly playable if
  someone extracts the raw archive with a hex editor. Key ships baked into the
  compiled client binary.
- Client reads the `.dat` via an index lookup and decrypts-in-memory per asset
  when loading — never writes decoded assets back to disk.
- **Be realistic about what this buys you**: this deters casual copying, it does
  not stop a determined reverse-engineer (the key has to live in the client to
  decode audio, so it's extractable in principle). Treat it as "raises the bar,"
  not DRM you can rely on absolutely.
- The content-validation script from §7 should run against the *unpacked* source
  sound dir before packing, so missing-sound errors are caught pre-build.

## 7b. Initial Weapon Roster

Data-driven per §7 — this is the starting content list, not final balance. Exact
numbers live in config, not here. Names use invented manufacturers with real-world
style alphanumeric model designations (own IP, no trademark entanglement) — this
reads like actual firearm naming conventions without being any specific real gun.
Rename/add freely; the config system doesn't care what a weapon is called.

- **Pistols**: `Grenner P9` (light sidearm, fast-draw), `Kovar M50` (heavy
  pistol, .50 cal, high damage/slow), `Ostmark VP18` (auto/machine pistol).
- **SMGs**: `Draeger SC9` (balanced standard SMG), `Voss MX4` (compact, high
  mobility/short range), `Halvorsen SR9-S` (integrally suppressed, stealth).
- **Assault Rifles**: `Berkel AR15` (standard AR), `Stahl G36B` (burst-fire),
  `Berkel CQ11` (carbine, short/mobile), `Roskam BR10` (battle rifle,
  hard-hitting/slow).
- **Shotguns**: `Falken 870P` (pump-action), `Voss AA12` (full-auto), `Kovar
  SD Compact` (sawed-off, close range/high spread).
- **LMGs**: `Roskam M240` (standard belt-fed LMG), `Stahl MG3H` (heavy barrel,
  huge belt, high suppression, slow reload/spin-up).
- **Sniper/Marksman**: `Halvorsen M98` (bolt-action, one-shot potential, slow),
  `Berkel SR25` (semi-auto designated marksman rifle).
- **Heavy/Launchers**: `Draeger RPG7` (rocket launcher), `Ostmark M203`
  (underbarrel/standalone grenade launcher), `Roskam M2HB` (mounted/turret
  heavy machine gun).
- **Melee**: `Falken Combat Knife`, `Kovar Tomahawk`, `Halvorsen Baton`
  (non-lethal/less-lethal, staff or specific modes).
- **Throwables**: `Ostmark M67 Frag`, `Voss M18 Smoke` (audio cue: muffles/
  distorts sound in radius — needs careful accessible design), `Stahl Flash-Stun`
  (audio-safe flashbang equivalent, not just a visual flash), `Draeger Incendiary`.
- **Deployables**: `Kovar Claymore` (proximity mine), `Roskam Ballistic Shield`
  (deployable cover), `Falken Resupply Crate` (ammo crate).

## 7c. Initial Vehicle Roster

- **Ground — light**: scout buggy (fast, unarmored, 2 seats).
- **Ground — transport**: armored personnel carrier (multi-seat, light mounted gun).
- **Ground — heavy**: main battle tank (driver + gunner, heavy cannon, slow turn).
- **Air — rotary**: attack helicopter (pilot + gunner, mounted weapons).
- **Air — fixed-wing**: light jet/attack plane (fast, bombing/strafing runs;
  needs strong audio design — full 3D positional audio, since fixed-wing
  awareness is the hardest accessibility case here).
- **Water**: patrol boat (mounted gun, coastal/river maps).

Each vehicle reuses the weapon system for any mounted armament (§7), and every
vehicle needs its own engine-loop/movement/damage/destruction sound set tagged
per the §6 naming convention.

## 8a. Staff System (Moderators / Admins / Devs)

A tiered, permission-based staff system, driven by the DB (§4a), not hardcoded
usernames. Every staff action is logged for accountability, and — since a chunk
of your player base and possibly your staff are screen-reader users — every staff
tool needs to be as accessible as the player-facing game (wx dialogs +
prism callouts, not a visual-only overlay).

**Role hierarchy** (config-driven so it's easy to add/rename tiers):
- **Owner/Lead Dev** — full access, including staff role assignment and server
  config.
- **Developer** — debug tools, spawn/despawn entities, teleport, config reload,
  access to logs/metrics; not necessarily player-discipline actions.
- **Admin** — full moderation powers plus economy/inventory adjustment, ban/unban,
  staff-chat oversight.
- **Senior Moderator** — moderation powers plus mute/kick history review, can
  approve trial mod actions.
- **Moderator** — kick, mute, warn, temp-ban, spectate, report review.
- **Trial Moderator** — reduced powers (mute/warn only, no bans), actions flagged
  for senior review — an onboarding tier.

**Permissions** should be granular flags (`can_ban`, `can_teleport`,
`can_spawn_entity`, `can_edit_economy`, `can_view_staff_chat`, `can_assign_roles`,
…) assigned per role (or per-user override), not a single rank number — lets you
hand a dev "spawn/teleport" without also handing them "ban," etc.

**Core staff tooling:**
- **Audio-accessible spectate mode**: follow a player's position and hear the
  world through their audio perspective (or an omniscient staff mix) — critical
  since a blind moderator can't rely on a visual spectate camera the way most
  games assume.
- Teleport to player / bring player to me.
- Kick, mute (timed), warn, temp-ban, permanent-ban, IP/hardware-ID ban as
  escalation tiers.
- Freeze/immobilize a player (for investigation without a full kick).
- Invisible/silent staff mode (observe without alerting nearby players).
- In-game staff-only chat channel, separate from player chat.
- Remote console / command access for devs (spawn entities, adjust world state,
  hot-reload weapon/vehicle configs without a full restart).
- **Player report system**: in-client "report player" flow feeding a staff queue,
  with recent-event context (last N kills/deaths/chat lines) attached automatically
  so staff aren't investigating blind.
- **Audit log** (`staff_actions` table, §4a): every staff action — who, target,
  timestamp, reason field (required, not optional) — queryable for later review
  and for an appeals process.
- **Ban appeals**: a lightweight process/table for players to contest a ban,
  routed to Admin+ for review.
- Staff actions rate-limited/confirmed for destructive ones (permanent ban, mass
  actions) to avoid a mis-click or compromised account doing wide damage.

## 8b. Lead Dev Tooling (Live-Ops)

Beyond staff moderation (§8a), Lead Dev/Developer roles get a live-ops layer for
shipping updates to a running game without needing a full manual redeploy each
time.

- **Client & server updater**: both ship with a built-in updater.
  - Server: on startup (or via a remote-triggered command), checks for a new
    release, downloads it, and can apply it with a controlled restart —
    ideally per-zone-worker rolling restart (§3) so the whole world doesn't drop
    at once as player counts grow.
  - Client: on launch, checks version against the server/update endpoint,
    downloads a delta patch if out of date, applies it, relaunches — the whole
    flow narrated via prism (update found, downloading, progress,
    restarting) so it's never a silent/invisible wait for a screen-reader user.
  - Both driven off a signed release manifest (version, checksum, changelog) so
    the updater can verify integrity before applying anything.
- **Sound archive live updates**: a Lead Dev tool to add new sound files to the
  source sound dir, re-run the packer (§7a) to rebuild `sounds.dat`, and reship
  it through the same update channel as a normal client patch — no need to
  reship the entire client build just to add sounds. The content-validation
  script (§7) runs automatically as part of this repack step.
- **Weapon creation & editing tool**: a wx-based in-app editor (Lead Dev/Dev
  only) for the weapon config system (§7):
  - Create a new weapon entry, set stats (damage, fire rate, range/falloff,
    magazine, reload, spread/recoil), pick behavior class (hitscan/projectile/
    explosive/melee/deployable), and assign sound keys from the current
    `sounds.dat` index via a searchable picker (no need to remember exact keys).
  - Live test-fire in a sandboxed/dev-only zone before publishing.
  - Validates against the same content-validation checks (no missing sound keys,
    stat ranges sane) before it can be published.
  - Publish either hot-reloads on live zone workers (no restart) or stages for
    the next scheduled restart, Lead Dev's choice per change.
  - Every create/edit is versioned and logged (ties into the `staff_actions`
    audit log, §8a) so balance history is reviewable.
- **Vehicle creation & editing tool**: same editor pattern as weapons — movement
  profile, armor/HP, seat layout, mounted weapon assignment (reuses the weapon
  config, so a new weapon is immediately available to mount), sound key
  assignment, sandboxed test-drive, validate, publish, versioned/logged.

## 9. Milestones

1. **Foundation**: server skeleton (auth sim loop, entity model), Postgres schema +
   migrations, TCP protocol, bare wx client that can connect, move, and see
   server-echoed state as text/log — prove the network and DB loop before
   touching audio.
2. **Accessible core loop**: wire in prism for movement/combat speech,
   basic positional audio, one weapon, one map zone, hit/damage/respawn working
   end-to-end, fully playable eyes-free.
3. **Scale-out**: gateway/zone-worker split (§3), interest management, spatial
   partitioning, connection pooling, load-test with thousands of simulated bot
   clients to validate the target player count before content work balloons the
   surface area.
4. **Content expansion**: full weapon roster (§7b), vehicle roster (§7c), sound
   integration and packing (§7a) once your sound dir lands, config validation
   tooling.
5. **Staff tooling**: role/permission system, spectate, moderation actions, audit
   log, report queue, appeals (§8a) — needs to land before any real playerbase,
   not after.
6. **Lead Dev live-ops tooling**: client/server updater, sound reshipping
   pipeline, weapon/vehicle creation & editing tools (§8b) — needed before you
   can iterate on balance/content without a full redeploy each time.
7. **Client build & packaging**: Nuitka compile pipeline, sound `.dat` packing
   integrated into the build, distributable installer/binary, wired into the
   updater from §8b.
8. **Polish/accessibility pass**: verbosity settings, remapping, onboarding/tutorial
   that's itself screen-reader-friendly, playtesting with actual screen-reader
   users before wider release.

## 10. Open Questions

- Exact target player count (2,000? 5,000? more?) — affects how many zone
  workers/cores to provision for and how aggressively to shard the map (§3).
- Anti-cheat priority — since the server's authoritative this is mostly covered,
  but worth flagging speed/rate-limit checks on intents explicitly, especially
  once staff tooling (teleport, spawn) exists as an attack surface if an account
  is compromised.
- Obfuscation strength for the sound `.dat` (§7a) — simple XOR (fast, weaker) vs.
  AES (slower, stronger) — worth deciding once you know how sensitive the asset
  library is.
- Economy/progression: is there anything to unlock (weapons/vehicles gated by
  progress) or is the full roster available to everyone from the start? Affects
  the `inventory` table design in §4a.
