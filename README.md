# Iron Front: Central Combat Simulator

A persistent, multiplayer, audio-first tactical combat simulator designed and built from the ground up to be **fully accessible to blind and low-vision players** as a first-class audience.

Unlike conventional games where accessibility is bolted on as an afterthought, Iron Front treats audio and speech as the primary rendering engine. Every piece of tactical data—player positioning, footsteps across varying surface materials, weapon discharges, incoming ballistic trajectories, vehicle engines, ambient acoustic zones, and environmental barriers—is delivered through real-time 3D positional audio and low-latency text-to-speech.

---

## Table of Contents

1. [Design Pillars](#1-design-pillars)
2. [Complete Keyboard Commands & Controls](#2-complete-keyboard-commands--controls)
   - [2.1 Core Movement & Locomotion](#21-core-movement--locomotion)
   - [2.2 Aiming & Directional Orientation](#22-aiming--directional-orientation)
   - [2.3 Combat & Weapon Handling](#23-combat--weapon-handling)
   - [2.4 Spatial Awareness & Tactical Probing](#24-spatial-awareness--tactical-probing)
   - [2.5 Vehicle Operations & Flight Controls](#25-vehicle-operations--flight-controls)
   - [2.6 Progression, Equipment & Inventory](#26-progression-equipment--inventory)
   - [2.7 Squad Tactical Communications](#27-squad-tactical-communications)
   - [2.8 Chat, Language Channels & Text Input](#28-chat-language-channels--text-input)
   - [2.9 Settings, Audio Mixer & Accessibility](#29-settings-audio-mixer--accessibility)
   - [2.10 Server & Network Diagnostics](#210-server--network-diagnostics)
   - [2.11 Modal Menu Navigation Reference](#211-modal-menu-navigation-reference)
   - [2.12 In-Game Chat Commands Reference](#212-in-game-chat-commands-reference)
   - [2.13 Desktop UI Shell & Editor Navigation](#213-desktop-ui-shell--editor-navigation)
3. [System Architecture](#3-system-architecture)
4. [Audio & Screen-Reader Technology](#4-audio--screen-reader-technology)
5. [Combat, Ballistics & Tactical Systems](#5-combat-ballistics--tactical-systems)
6. [Vehicle Simulation & Flight Model](#6-vehicle-simulation--flight-model)
7. [Progression, Skills & Ranks](#7-progression-skills--ranks)
8. [Content Rosters](#8-content-rosters)
   - [8.1 Weapon Armory](#81-weapon-armory)
   - [8.2 Vehicle Fleet](#82-vehicle-fleet)
   - [8.3 Loadout Presets](#83-loadout-presets)
   - [8.4 Weapon Attachments](#84-weapon-attachments)
9. [Staff Moderation & Administration](#9-staff-moderation--administration)
10. [Developer & Live-Ops Tooling](#10-developer--live-ops-tooling)
11. [Configuration & Environment Variables](#11-configuration--environment-variables)
12. [Installation & Quickstart Guide](#12-installation--quickstart-guide)

---

## 1. Design Pillars

1. **Audio-First, Not Audio-Also:** Every cue a sighted player receives visually (enemy positions, compass directions, weapon discharge types, projectile whizzes, health state, physical terrain) has an immediate, unambiguous acoustic or spoken equivalent fast enough for high-stakes combat.
2. **Persistent Single World, Not Matches:** No lobby waiting rooms or round resets. Players connect to an always-on persistent simulation, engage in combat, respawn instantly upon defeat, and log out on their own terms.
3. **Scale Through Sharding & Interest Management:** The world is divided into contiguous spatial regions handled by dedicated worker processes. Clients only receive network state and audio updates within their immediate interest/hearing radius (~100m) or for explicitly tracked entities (such as squad mates), preventing audio feed overload.
4. **Data-Driven Extensibility:** All weapons, vehicles, attachments, loadouts, skills, ranks, and staff permissions are defined in validated JSON files, allowing balance adjustments and roster expansions without modifying core simulation logic.
5. **Universal Screen-Reader Support:** Integrates directly with screen readers (NVDA, JAWS, Orca, VoiceOver, SAPI) via Prism, guaranteeing zero reliance on visual focus trees during active combat.

---

## 2. Complete Keyboard Commands & Controls

The keyboard controls in Iron Front are specifically designed for complete non-visual operation. Movement is continuous and facing-relative, turning utilizes discrete compass snapping, and aiming incorporates a forgiving client-side lock-on assist cone. All game actions are fully remappable and persist automatically to disk.

### Master Keybindings Overview

| Action Identifier | Default Key | Mode / Context | Description |
| :--- | :--- | :--- | :--- |
| `move_forward` | `Up Arrow` | Foot / Ground / Water | Walk or drive forward (held) |
| `move_backward` | `Down Arrow` | Foot / Ground / Water | Walk or reverse backward (held) |
| `strafe_left` | `Left Arrow` | Foot | Strafe left relative to facing (held) |
| `strafe_right` | `Right Arrow` | Foot | Strafe right relative to facing (held) |
| `sprint` | `Shift` (Held) | Foot | Modifier: Boosts movement speed by 1.8x |
| `jump` | `Space` | Foot | Jump over obstacles / vertical climb |
| `turn_left` | `Q` | All | Snap facing counter-clockwise to nearest 45° compass notch |
| `turn_right` | `E` | All | Snap facing clockwise to nearest 45° compass notch |
| `fire` | `Left Control` / `Right Control` | Foot / Vehicle Gunner | Fire equipped weapon / vehicle mounted gun |
| `reload` | `R` | Foot | Reload active weapon magazine |
| `throw` | `G` | Foot | Throw projectile / explosive / deployable alt-fire |
| `interact` | `F` | Foot | Pick up loot piles / open resupply crates |
| `where_am_i` | `F4` | Gameplay | Spoken orientation: zone name, coordinates, cardinal facing |
| `radar_probe` | `F6` | Gameplay | Sonar probe: distance and surface tiletype directly ahead |
| `enter_vehicle` | `B` | Proximity | Board nearest vehicle / Exit current vehicle seat |
| `switch_seat` | `M` | Vehicle (Dev Build) | Cycle seats within current vehicle (driver ↔ gunner) |
| `climb` | `Page Up` | Aircraft Pilot | Increase altitude / ascent (held) |
| `descend` | `Page Down` | Aircraft Pilot | Decrease altitude / descent / landing (held) |
| `weapon_select` | `V` | Gameplay Modal | Open full weapon armory selection menu |
| `loadout_select` | `L` | Gameplay Modal | Open preset loadout selection menu |
| `attachments` | `O` | Gameplay Modal | Open attachment purchase/equip menu for current weapon |
| `inventory` | `I` | Gameplay | Spoken readout of carried throwables and consumables |
| `skills` | `Z` | Gameplay Modal | Open skill tree menu to browse, buy, or activate perks |
| `my_stats` | `F7` | Gameplay | Spoken readout of kills, deaths, K/D, XP, rank, and playtime |
| `leaderboard` | `F8` | Gameplay | Spoken readout of top players by kill count |
| `squad_status` | `J` | Gameplay | Spoken squad roster with relative clock-face bearings |
| `squad_chat` | `K` | Gameplay Modal | Open dedicated squad chat compose box |
| `squad_accept` | `Y` | Gameplay | Accept incoming squad invitation |
| `squad_decline` | `N` | Gameplay | Decline incoming squad invitation |
| `chat_global` | `/` (Slash) | Gameplay Modal | Open global/language chat compose box (supports slash commands) |
| `chat_local` | `\` (Backslash) | Gameplay Modal | Open map proximity chat compose box (100m radius) |
| `channel_select` | `F5` | Gameplay Modal | Select language channel for global chat (24 languages) |
| `chat_settings` | `F9` | Gameplay Modal | Chat verbosity toggles (mute/unmute individual streams) |
| `audio_settings` | `F12` | Gameplay Modal | Audio category mixer (adjust volume / mute per FMOD bus) |
| `remap` | `F11` | Gameplay Modal | Interactive spoken keybinding remapping utility |
| `tutorial` | `F10` | Gameplay | Replay current tutorial step or restart onboarding coach |
| `online_players` | `F1` | Gameplay | Spoken readout of online player count and player list |
| `server_uptime` | `F2` | Gameplay | Spoken readout of server uptime |
| `ping` | `F3` | Gameplay | Spoken ping latency measurement (round-trip time in ms) |
| `menu` | `Escape` | Gameplay / Modal | Cancel modal / Return to map selection / Stop spectating |

---

### 2.1 Core Movement & Locomotion

Movement on foot is continuous and calculated relative to your current facing angle:

- **Move Forward (`Up Arrow`)**: Hold to jog forward at base pace (~6 m/s). Footstep audio dynamically matches the surface tile beneath your feet (grass, concrete, hardwood, water, metal, etc.).
- **Move Backward (`Down Arrow`)**: Hold to backpedal directly opposite your current facing.
- **Strafe Left (`Left Arrow`)**: Hold to sidestep 90° to your left without altering your facing angle.
- **Strafe Right (`Right Arrow`)**: Hold to sidestep 90° to your right without altering your facing angle.
- **Sprint Modifier (`Shift` Held)**: Holding Shift alongside movement keys multiplies your velocity by **1.8x** (~10.8 m/s). Sprinting drains your sprint budget unless upgraded via the skill tree.
- **Jump (`Space`)**: Triggers an upward impulse allowing you to clear obstacles, curbs, and staircases.

---

### 2.2 Aiming & Directional Orientation

Combat in Iron Front does not require a mouse. Facing and aiming utilize discrete compass increments combined with intelligent lock-on assistance:

- **Snap Turn Left (`Q`)**: Snaps your character's facing counter-clockwise to the nearest 45° compass notch (North, Northwest, West, Southwest, South, Southeast, East, Northeast).
- **Snap Turn Right (`E`)**: Snaps your character's facing clockwise to the nearest 45° compass notch.
- **Client-Side Lock-On Assist**: When pressing Fire (`Control`), the client evaluates all living targets inside a **15° assist cone** along your facing vector. If a target is detected within range, your aim instantly snaps to center on the closest target, allowing forgiving, tactile non-visual aiming while server hitscan remains authoritative.

---

### 2.3 Combat & Weapon Handling

- **Fire Active Weapon (`Control`)**: Discharges your currently equipped weapon. Automatic weapons repeat fire while held; semi-automatic and burst weapons fire discrete volleys. Firing produces stereo/3D sound cues for nearby players, an audio hitmarker upon landing a hit, or an empty chamber click when the magazine is dry.
- **Reload (`R`)**: Initiates magazine reload. A spoken "Reloading" cue plays; upon completion, TTS confirms with "Reloaded, X rounds." Other nearby players hear your reloading sound, providing valuable tactical positioning intelligence.
- **Throw / Alt-Fire (`G`)**: Throws grenades, tosses deployables, or hurls melee weapons (like combat knives or tomahawks). Only functions if the active weapon supports projectile or explosive behavior.
- **Interact (`F`)**: Contextual interaction key. Gathers nearby dropped supply piles and loot crates within interaction range.

---

### 2.4 Spatial Awareness & Tactical Probing

- **"Where Am I" Readout (`F4`)**: Instantly queries the local map topology and speaks your current orientation:
  - Example: *"facing northeast, at 25, 42, in the courtyard"*
- **Radar Sonar Probe (`F6`)**: Emits a directional acoustic probe along your facing vector up to 30 meters ahead:
  - Obstacle detected: Speaks surface material and exact distance (e.g., *"wallbrick, 14 meters"*).
  - Clear path: Speaks *"Nothing in range."*
  - Drop-off / Ledge: Triggers an audio warning cue if the probe encounters an open ledge or pitfall.

---

### 2.5 Vehicle Operations & Flight Controls

- **Enter / Exit Vehicle (`B`)**: If standing within vehicle boarding range, mounts the nearest vehicle and assigns you to the first open seat (driver, gunner, or passenger). If already seated, dismounts the vehicle immediately.
- **Cycle Vehicle Seats (`M`)**: *(Dev builds only)* Cycles your seat between Driver, Gunner, and Passenger positions without dismounting.
- **Vehicle Throttle & Steering (`Up` / `Down` / `Q` / `E`)**:
  - In Driver seat: `Up` accelerates forward, `Down` reverses at 50% speed. `Q` and `E` turn the vehicle's chassis.
  - In Turreted Gunner seat: `Q` and `E` independently rotate the 360° turret without turning the hull.
  - Engine Pitch: Vehicle engine pitch scales dynamically with speed (from idle pitch 1.0 up to 1.3 at maximum velocity).
- **Air Vehicle Altitude Controls (`Page Up` / `Page Down`)**:
  - **Climb (`Page Up` Held)**: Drives vertical ascent up to the aircraft's configured ceiling (`max_altitude`). Transitioning above wheels-off height triggers the spoken announcement *"Airborne."*
  - **Descend (`Page Down` Held)**: Decreases altitude. Descending past the minimum flight threshold automatically settles the landing gear and announces *"Landed."*
  - **Fixed-Wing Cruise**: Jets automatically cruise forward in flight; pilots steer heading and manage altitude.

---

### 2.6 Progression, Equipment & Inventory

- **Browse Weapon Roster (`V`)**: Opens the weapon selection browser:
  - `Up Arrow` / `Down Arrow`: Browse the alphabetical roster of all 31 weapons.
  - `Enter`: Instantly equip the highlighted weapon.
  - `Escape`: Cancel selection.
- **Browse Loadout Presets (`L`)**: Opens the loadout preset menu:
  - `Up Arrow` / `Down Arrow`: Browse presets (*Rifleman*, *Breacher*, *Marksman*, *Gunner*, *Engineer*).
  - `Enter`: Apply preset, outfitting weapons and consumables.
  - `Escape`: Cancel.
- **Weapon Attachments Menu (`O`)**: Opens attachment options for your current weapon:
  - `Up Arrow` / `Down Arrow`: Browse available attachments (Suppressors, Extended Mags, Long Barrels, Chokes, Match Triggers).
  - TTS narrates whether the attachment fits, whether you already own it, and its skill point cost.
  - `Enter`: Purchase and equip attachment.
  - `Escape`: Cancel.
- **Inventory Status (`I`)**: Speaks your carried tactical equipment and consumable inventory counts (frag grenades, smoke canisters, claymores, resupply crates).
- **Skill Tree Menu (`Z`)**: Accesses persistent character skill perks:
  - `Up Arrow` / `Down Arrow`: Browse skills (Quick Reload, Steady Aim, Sprint Endurance, Grenade Knowledge, Sprint Burst).
  - TTS narrates current level, maximum level, description, point cost, unlock rank, and active cooldown status.
  - `Enter`: Purchase the next skill level, or trigger active skills (like Sprint Burst).
  - `Escape`: Close menu.
- **My Stats Readout (`F7`)**: Speaks comprehensive player metrics: kills, deaths, K/D ratio, lifetime XP, current military rank, XP required for next rank, and total playtime.
- **Server Leaderboard (`F8`)**: Queries and speaks the top players on the server ranked by total kills.

---

### 2.7 Squad Tactical Communications

Squads allow up to 6 players to coordinate with dedicated voice channels and tracking:

- **Squad Status (`J`)**: Speaks all squad members along with **clock-face relative directions and distances**, eliminating the need for mental trigonometry:
  - Example: *"Alice, 12 o'clock, 15 meters. Bob, 3 o'clock, 40 meters."*
- **Squad Chat (`K`)**: Opens text compose mode directed exclusively to squad members.
- **Accept Squad Invite (`Y`)**: One-touch acceptance of incoming squad invitations.
- **Decline Squad Invite (`N`)**: One-touch rejection of incoming squad invitations.

---

### 2.8 Chat, Language Channels & Text Input

- **Global Chat (`/`)**: Opens global chat composition. Enter message and press `Enter` to send; press `Escape` to cancel. Also serves as the command line for `/pm`, `/r`, `/sq`, and `/st` commands.
- **Map Proximity Chat (`\`)**: Opens local area chat, audible only to players within a **100-meter radius**.
- **Select Language Channel (`F5`)**: Global chat is partitioned into 24 language channels. Pressing `F5` opens the selector:
  - `Up Arrow` / `Down Arrow`: Cycle available languages (English, Spanish, French, German, Portuguese, Italian, Dutch, Swedish, Polish, Czech, Romanian, Greek, Ukrainian, Russian, Turkish, Arabic, Hebrew, Hindi, Chinese, Japanese, Korean, Vietnamese, Thai, Indonesian).
  - `Enter`: Confirm selection.
  - `Escape`: Cancel.
- **Chat Verbosity Settings (`F9`)**: Customizes your audio feed by muting or unmuting specific chat channels:
  - Streams: *Global chat*, *Map chat*, *Squad chat*, *Private messages*, *Kill feed*.
  - `Up Arrow` / `Down Arrow`: Browse streams.
  - `Enter` / `Space`: Toggle between *Audible* and *Muted*.
  - `Escape`: Save preferences and exit.

---

### 2.9 Settings, Audio Mixer & Accessibility

- **Onboarding Tutorial Coach (`F10`)**: Launches or replays the interactive 6-step spoken tutorial:
  - Step 1: Locomotion & footstep recognition
  - Step 2: Compass-snap turning
  - Step 3: Orientation via `F4`
  - Step 4: Sonar probing via `F6`
  - Step 5: Weapon firing & reloading
  - Step 6: Text communication
  - If finished, pressing `F10` restarts the tutorial from Step 1.
- **Spoken Key Remapper (`F11`)**: Full in-game key remapping utility:
  - `Up Arrow` / `Down Arrow`: Browse through all game actions and hear current assignments.
  - `Enter`: Select action to rebind (TTS prompts: *"Press the new key for [action]"*).
  - Press any key: Binds the new key. If the key was previously bound to another action, the conflict is automatically resolved and announced.
  - `Escape`: Cancel rebinding or exit menu.
- **Audio Bus Mixer (`F12`)**: Adjusts volume levels for individual FMOD audio buses:
  - Categories: *movement*, *combat*, *ambience*, *ui*, *voice*, *vehicle*.
  - `Up Arrow` / `Down Arrow`: Select category.
  - `Left Arrow`: Decrease bus volume by 10%.
  - `Right Arrow`: Increase bus volume by 10%.
  - `Enter`: Toggle mute (switches between 0% and 100%).
  - `Escape`: Save settings to `audio.json` and exit.
- **Map Menu / Cancel (`Escape`)**: Closes any active modal dialog. In normal gameplay, returns to the live map selector without another login. When spectating as staff, exits spectate mode.

---

### 2.10 Server & Network Diagnostics

- **Online Players Query (`F1`)**: Sends an intent to the server and speaks the current count of connected players along with their usernames.
- **Server Uptime Query (`F2`)**: Speaks how long the current server cluster has been continuously running.
- **Ping Latency Check (`F3`)**: Sends a timestamped ping packet and speaks the round-trip network latency in milliseconds.

---

### 2.11 Modal Menu Navigation Reference

When navigating modal menus in Iron Front, standard gameplay inputs are temporarily suspended in favor of modal navigation keys:

| Menu Mode | Activated By | Navigation Keys | Action / Select Key | Cancel / Exit Key |
| :--- | :--- | :--- | :--- | :--- |
| **Global / Map / Squad Chat** | `/`, `\`, `K` | Text Typing | `Enter` (Send) | `Escape` (Cancel) |
| **Language Channel Select** | `F5` | `Up` / `Down` | `Enter` (Confirm) | `Escape` (Cancel) |
| **Chat Verbosity Settings** | `F9` | `Up` / `Down` | `Enter` / `Space` (Toggle) | `Escape` (Save & Close) |
| **Weapon Selection Menu** | `V` | `Up` / `Down` | `Enter` (Equip) | `Escape` (Cancel) |
| **Loadout Selection Menu** | `L` | `Up` / `Down` | `Enter` (Apply) | `Escape` (Cancel) |
| **Skill Tree Menu** | `Z` | `Up` / `Down` | `Enter` (Buy / Activate) | `Escape` (Close) |
| **Weapon Attachments Menu** | `O` | `Up` / `Down` | `Enter` (Purchase) | `Escape` (Close) |
| **Key Remapper (Browse)** | `F11` | `Up` / `Down` | `Enter` (Choose Action) | `Escape` (Close) |
| **Key Remapper (Press)** | `F11` → `Enter` | Any Key | Press desired key | `Escape` (Cancel) |
| **Audio Bus Mixer** | `F12` | `Up` / `Down` (Category), `Left` / `Right` (Vol) | `Enter` (Mute / Restore) | `Escape` (Save & Close) |

---

### 2.12 In-Game Chat Commands Reference

Chat commands are executed by pressing `/` (Global Chat), typing the command string, and pressing `Enter`.

#### Private Messaging
- `/pm <player> <message>`: Sends a private whisper to the specified player.
- `/r <message>`: Quickly replies to the sender of the last private message received.

#### Squad Management
- `/sq create <name>`: Forms a new squad with the specified name and makes you the squad leader.
- `/sq invite <player>`: Sends a squad invitation to the target player (leader only).
- `/sq kick <player>`: Removes a player from your squad (leader only).
- `/sq leave`: Leaves your current squad.
- `/sq disband`: Disbands the squad entirely (leader only).

#### Staff Administration & Moderation
*(Permission-gated based on staff role hierarchy; unauthorized commands return a polite refusal)*
- `/st kick <player> [reason]`: Kicks a player from the server.
- `/st warn <player> [reason]`: Issues an official recorded warning to a player.
- `/st mute <player> <minutes>`: Mutes a player's chat privileges for the specified duration.
- `/st freeze <player>`: Immobilizes a player, preventing all movement and combat actions.
- `/st unfreeze <player>`: Restores movement and actions to a frozen player.
- `/st tempban <player> <hours> [reason]`: Issues a temporary ban for a given number of hours.
- `/st ban <player> [reason] confirm`: Permanently bans a player. Requires explicit `confirm` suffix to avoid accidental bans.
- `/st goto <player>`: Teleports your staff avatar directly to the target player's position.
- `/st bring <player>`: Teleports the specified player to your current coordinates.
- `/st invisible`: Toggles staff invisibility mode (silent observation without radar/footstep detection).
- `/st spectate <player>`: Enters first-person audio spectating mode, hearing the simulation from the target player's audio perspective. Press `Escape` or `/st spectate` to stop.
- `/st staffchat <message>`: Sends a message to the private, cross-server staff chat channel.
- `/st report <player> [reason]`: Submits an incident report including recent combat and chat logs.
- `/st reports`: Displays pending player reports in the moderation queue.
- `/st appeals`: Displays pending ban appeals submitted by players.
- `/st approve <appeal-id>`: Approves a ban appeal and restores player account access.
- `/st deny <appeal-id>`: Denies a ban appeal.
- `/st setrole <player> <role>`: Assigns a staff role (`player`, `moderator`, `admin`, `owner`).
- `/st setoverride <player> <permission> [grant|revoke|clear]`: Overrides a specific permission flag for a player.
- `/st serverupdate confirm`: Initiates a graceful rolling server update and worker restart.

---

### 2.13 Desktop UI Shell & Editor Navigation

The initial launcher and administration tools utilize native Windows accessible dialogs powered by wxPython:

- **Navigation**: `Tab` moves forward through controls; `Shift + Tab` moves backward.
- **Activation**: `Space` or `Enter` activates the focused button or toggles checkboxes.
- **Keyboard Accelerators (Mnemonics)**:
  - `Alt + U`: Focus Username field
  - `Alt + P`: Focus Password field
  - `Alt + L`: Trigger Log In button
  - `Alt + R`: Trigger Register button
  - `Alt + B`: Trigger Back to Main Menu button
  - `Alt + A`: Focus Appeal text input / Send Appeal button
  - `Alt + C`: Connect in Ops Dashboard / Data Editor
  - `Alt + S`: Search sounds / Speak metrics
  - `Alt + T`: Run test fire / test drive in Data Editor

---

## 3. System Architecture

To support thousands of concurrent players in a single continuous world, Iron Front employs a distributed process topology:

```
                            ┌────────────────────────┐
                            │     Gateway Process    │
                            │  (TCP Accept, Auth,    │
                            │   Curve25519 Handshake)│
                            └───────────▲────────────┘
                                        │ IPC
            ┌───────────────────────────┼───────────────────────────┐
            │                           │                           │
    ┌───────▼────────┐        ┌─────────▼────────┐        ┌─────────▼────────┐
    │  Zone Worker 1  │        │  Zone Worker 2   │        │  Zone Worker N   │
    │ (Region A Map)  │◄──IPC─►│ (Region B Map)   │◄──IPC─►│ (Region C Map)   │
    │  Physics & Sim  │        │  Physics & Sim   │        │  Physics & Sim   │
    │  Interest Mgmt  │        │  Interest Mgmt   │        │  Interest Mgmt   │
    └───────┬─────────┘        └────────┬─────────┘        └────────┬─────────┘
            │                           │                           │
            └─────────────┬─────────────┴─────────────┬─────────────┘
                          │                           │
                   ┌──────▼──────┐             ┌──────▼──────┐
                   │ PostgreSQL  │             │   Live-Ops  │
                   │ Persistence │             │   Control   │
                   └─────────────┘             └─────────────┘
```

- **Gateway Process**: Serves as the single client-facing network boundary. It performs cryptographic handshakes, authenticates credentials against PostgreSQL, decrypts inbound intents, and proxies traffic to the appropriate zone worker.
- **Zone Workers**: The persistent map is partitioned into spatial regions, each simulated by a dedicated worker on its own CPU core. Workers run at 20 Hz, simulating entity physics, vehicle mechanics, projectile trajectories, and interest management.
- **Seamless Boundary Handoff**: When a player crosses from one region into another, the gateway re-routes their session without loading screens, disconnects, or audio interruption.
- **Authoritative Server**: All positions, hitscan rays, ballistic arcs, blast occlusions, and damage values are computed authoritatively on the server. Clients send intent; the server broadcasts state deltas.

---

## 4. Audio & Screen-Reader Technology

### 3D Positional Audio (FMOD Studio Engine)
The client integrates the FMOD Studio sound engine through `pyfmodex`:
- **Listener Positioning**: Listener position, velocity, and facing orientation update each frame in 3D space.
- **Rolloff & Attenuation Curves**: Audio categories use custom logarithmic rolloff curves:
  - *Movement*: Attenuates over short ranges (audible up to ~25m) so players can track footsteps without clutter.
  - *Combat*: Gunfire and detonations carry over medium-to-long distances (~100m+).
  - *Vehicle*: Engines use wide rolloff curves (~150m+) so approaching armor or aircraft can be heard early.
- **Footstep Material Registry**: The terrain platform underneath the player dictates footstep sound sets (dirt, grass, metal, concrete, wood, water).
- **Acoustic Occlusion & Smoke Simulation**: When smoke grenades detonate, they generate spherical occlusion zones. Audio traveling through smoke is dynamically filtered and muffled up to a maximum cap of **75% occlusion**, maintaining spatial awareness without cutting off the player's primary sensory channel.
- **Flash-Stun Audio Simulation**: Flashbangs trigger a disorienting tinnitus ring and a spoken stun countdown rather than a visual whiteout screen.

### Screen-Reader Integration (Prism)
Screen-reader speech synthesis is handled through **Prism** (`prismatoid`):
- **Universal Auto-Detection**: Automatically detects and connects to running screen readers (NVDA, JAWS, VoiceOver, Orca) or falls back to system TTS engines (Windows SAPI).
- **Strict Priority Queuing**:
  - `Priority.AMBIENT`: Chat typing echo, background notices (queued).
  - `Priority.NORMAL`: Status queries, menu navigation, chat messages.
  - `Priority.COMBAT`: Urgent tactical events (incoming damage, low health alerts, elimination notices, stun status) **immediately interrupt** any currently playing speech.
- **Client-Side Localization**: Spoken announcements are translated client-side via `.lng` tables (`content/lang/`), allowing international players to hear game events in their native language without server-side overhead.

### Sighted Player Visual HUD
While Iron Front is audio-first, sighted playtesters and mixed teams can enable an optional 2D top-down visual HUD by setting `IRON_FRONT_VISUAL_HUD=1`. The HUD renders a 2D radar display showing map boundaries, player markers, enemy positions, vehicles, and facing indicators.

---

## 5. Combat, Ballistics & Tactical Systems

Weapon behavior is split into five distinct functional classes:

1. **Hitscan (`hitscan`)**: Instantaneous line-of-sight raycasts along the shooter's facing cone (rifles, shotguns, handguns). Hit resolution applies linear damage falloff from `max_damage` down to `min_damage` based on target distance.
2. **Finite Projectile (`projectile`)**: Physical projectiles that travel through world space at specified velocities (e.g., rocket-propelled grenades, guided missiles). Projectiles emit in-flight travel loops so players can hear incoming ordnance.
3. **Explosive Detonation (`explosive`)**: Munitions that detonate upon impact, range limit, or fuse timers. Blast damage decreases linearly from the epicenter to the blast radius boundary. Map walls and solid cover occlude blast damage.
4. **Melee (`melee`)**: Ultra-short range instant strikes (knives, tomahawks, batons). Certain melee weapons feature alternative thrown modes via `G`.
5. **Deployables (`deployable`)**: Tactical gear anchored in world space:
   - *Kovar Claymore*: Directional proximity mine that detonates when enemy entities enter its trip cone.
   - *Roskam Ballistic Shield*: Portable barricade that blocks hitscan rounds and absorbs explosive shrapnel.
   - *Falken Resupply Crate*: Stationary supply station that refills ammunition upon interaction (`F`).

---

## 6. Vehicle Simulation & Flight Model

Iron Front features deep vehicle mechanics spanning three distinct environments:

### Ground Armor & Transport
- **Voss Scout Buggy**: Unarmored, high-speed reconnaissance vehicle with driver and passenger seats.
- **Roskam APC**: Heavily armored personnel carrier carrying a driver, a turret gunner operating a heavy machine gun, and two infantry passengers.
- **Stahl MBT**: Main Battle Tank featuring heavy hull plating, driver controls, and an independently aiming 360° turret cannon.

### Naval Craft
- **Roskam Patrol Boat**: Water-restricted combat boat equipped with a mounted machine gun, driver, and passenger seating. Watercraft can only navigate water-classified platform tiles.

### Rotary & Fixed-Wing Aviation
- **Voss Attack Helicopter**: Rotary aircraft with vertical climb and hover capabilities. Piloted via `Page Up` (climb) and `Page Down` (descend); features an independent gunner seat for air-to-ground strikes.
- **Ostmark Attack Jet**: Fixed-wing strike aircraft designed for high-speed runs. Once airborne above its wheels-off altitude threshold, the jet maintains continuous forward cruising speed. Fixed-wing flybys produce pronounced 3D Doppler engine pitch shifts.

---

## 7. Progression, Skills & Ranks

### Experience & Military Ranks
Eliminating opponents awards **100 XP** per kill. Lifetime XP accumulates monotonically and advances your military rank:

| Rank Name | Required XP | Skill Unlocks |
| :--- | :--- | :--- |
| **Recruit** | 0 XP | Steady Aim |
| **Private** | 500 XP | Quick Reload, Grenade Knowledge |
| **Corporal** | 1,500 XP | Sprint Endurance |
| **Sergeant** | 3,000 XP | Sprint Burst (Active Skill) |
| **Staff Sergeant** | 5,000 XP | Advanced Attachments |
| **Gunnery Sergeant** | 7,500 XP | Mastery Perks |
| **Lieutenant** | 10,500 XP | Squad Leadership Bonuses |
| **Captain** | 14,000 XP | Senior Tactician Status |
| **Major** | 18,000 XP | Elite Armory Access |
| **Colonel** | 22,500 XP | Veteran Status |
| **General** | 27,500 XP | Top Tier Standing |

### Skill Tree
Players earn **1 Skill Point for every 500 XP**. Points can be spent in the Skill Menu (`Z`):
- **Quick Reload**: Passive. Decreases reload time by 15% per level (Levels 1–3).
- **Steady Aim**: Passive. Reduces weapon bullet spread by 10% per level (Levels 1–3).
- **Sprint Endurance**: Passive. Increases sprint stamina and efficiency by 10% per level (Levels 1–3).
- **Grenade Knowledge**: Passive. Increases starting deployables/throwables count by +1 per level (Levels 1–2).
- **Sprint Burst**: Active. Triggers a +50% sprint speed burst lasting 10 seconds (60-second cooldown).

---

## 8. Content Rosters

### 8.1 Weapon Armory

| Weapon ID | Display Name | Category | Behavior | Caliber / Ammo | Mag Size |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `grenner_p9` | Grenner P9 | Handgun | Hitscan | 9x19mm | 15 |
| `kovar_m50` | Kovar M50 | Handgun | Hitscan | .50 AE | 7 |
| `ostmark_vp18` | Ostmark VP18 | Machine Pistol | Hitscan | 9x19mm | 18 |
| `berkel_ar15` | Berkel AR15 | Assault Rifle | Hitscan | 5.56x45mm | 30 |
| `berkel_cq11` | Berkel CQ11 | Carbine | Hitscan | 5.56x45mm | 30 |
| `stahl_g36b` | Stahl G36B | Assault Rifle | Hitscan | 5.56x45mm | 30 |
| `roskam_br10` | Roskam BR10 | Battle Rifle | Hitscan | 7.62x51mm | 20 |
| `draeger_sc9` | Draeger SC9 | SMG | Hitscan | 9x19mm | 30 |
| `halvorsen_sr9s`| Halvorsen SR9-S | Suppressed SMG | Hitscan | 9x19mm | 30 |
| `voss_mx4` | Voss MX4 | Compact SMG | Hitscan | 9x19mm | 30 |
| `falken_870p` | Falken 870P | Shotgun | Hitscan Spread | 12 Gauge | 8 |
| `kovar_sd_compact`| Kovar SD Compact| Sawed-off Shotgun| Hitscan Spread | 12 Gauge | 2 |
| `voss_aa12` | Voss AA12 | Auto Shotgun | Hitscan Spread | 12 Gauge | 20 |
| `roskam_m240` | Roskam M240 | LMG | Hitscan | 7.62x51mm | 100 |
| `stahl_mg3h` | Stahl MG3H | Heavy LMG | Hitscan | 7.62x51mm | 150 |
| `berkel_sr25` | Berkel SR25 | Marksman Rifle | Hitscan | 7.62x51mm | 20 |
| `halvorsen_m98` | Halvorsen M98 | Sniper Rifle | Hitscan | .338 Lapua | 5 |
| `draeger_rpg7` | Draeger RPG7 | Rocket Launcher | Projectile Explosive| 85mm Rocket | 1 |
| `draeger_fgm9` | Draeger FGM9 | Guided Missile | Guided Projectile | Heavy Missile | 1 |
| `ostmark_m203` | Ostmark M203 | Grenade Launcher| Projectile Explosive| 40mm Grenade | 1 |
| `roskam_m2hb` | Roskam M2HB | Heavy Machine Gun| Hitscan | .50 BMG | 100 |
| `falken_combat_knife`| Combat Knife | Melee / Thrown | Melee & Thrown | Blade | N/A |
| `kovar_tomahawk`| Kovar Tomahawk | Melee / Thrown | Melee & Thrown | Blade | N/A |
| `halvorsen_baton`| Halvorsen Baton | Melee | Melee Non-lethal | Stun | N/A |
| `ostmark_m67_frag`| M67 Frag Grenade| Throwable | Explosive Fuse | Shrapnel | N/A |
| `voss_m18_smoke`| M18 Smoke | Throwable | Audio Muffling | Smoke Agent | N/A |
| `stahl_flash_stun`| Flash-Stun Grenade| Throwable | Audio Disorient | Stun Charge | N/A |
| `draeger_incendiary`| Incendiary Bomb | Throwable | Fire Area Damage | Thermite | N/A |
| `kovar_claymore`| Kovar Claymore | Deployable | Proximity Explosive| Mine | N/A |
| `roskam_ballistic_shield`| Ballistic Shield| Deployable | Cover Collider | Shield Plate | N/A |
| `falken_resupply_crate`| Resupply Crate | Deployable | Ammo Dispenser | Supplies | N/A |

### 8.2 Vehicle Fleet

| Vehicle ID | Display Name | Domain | Seats | Armament | Armor HP | Speed |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `voss_scout_buggy` | Voss Scout Buggy | Ground | 2 (Driver, Pass) | None | 250 | 22 u/s |
| `roskam_apc` | Roskam APC | Ground | 4 (Driver, Gunner, 2 Pass)| Mounted MG (`roskam_m2hb`) | 750 | 14 u/s |
| `stahl_mbt` | Stahl MBT | Ground | 2 (Driver, Gunner) | Turret Cannon | 1200 | 9 u/s |
| `roskam_patrol_boat`| Patrol Boat | Water | 3 (Driver, Gunner, Pass) | Mounted MG (`roskam_m2hb`) | 500 | 16 u/s |
| `voss_attack_helicopter`| Attack Helicopter | Air (Rotary) | 2 (Pilot, Gunner) | Rockets & Cannon | 600 | 25 u/s |
| `ostmark_attack_jet` | Attack Jet | Air (Fixed-Wing)| 1 (Pilot) | Mounted Strike Cannon | 450 | 45 u/s |

### 8.3 Loadout Presets

- **Rifleman (`default`)**: Versatile front-line soldier.
  - Weapons: `berkel_ar15`, `grenner_p9`, `falken_combat_knife`, `ostmark_m67_frag` (x2).
- **Breacher (`breacher`)**: Close-quarters room clearing and tactical control.
  - Weapons: `stahl_g36b`, `kovar_m50`, `stahl_flash_stun` (x2), `kovar_claymore` (x1).
- **Marksman (`marksman`)**: Long-range precision reconnaissance.
  - Weapons: `halvorsen_m98`, `kovar_sd_compact`, `voss_m18_smoke` (x2).
- **Gunner (`gunner`)**: Heavy suppression and fire superiority.
  - Weapons: `roskam_m240`, `grenner_p9`, `voss_aa12`, `voss_m18_smoke` (x3).
- **Engineer (`engineer`)**: Area fortification and team ammo support.
  - Weapons: `voss_mx4`, `ostmark_vp18`, `kovar_claymore` (x2), `falken_resupply_crate` (x1).

### 8.4 Weapon Attachments

- **Suppressor (`suppressor`)**: Eliminates gunshot sound signature; suppresses audible combat rolloff. Compatible with primary and secondary weapons (Cost: 3 points).
- **Extended Magazine (`extended_mag`)**: Increases magazine ammunition capacity by **25%** (Cost: 2 points).
- **Long Barrel (`long_barrel`)**: Extends effective damage falloff range by **+8 meters** (Cost: 2 points).
- **Choke Tube (`choke_tube`)**: Tightens pellet spread by **25%** on shotguns (`falken_870p`, `voss_aa12`) (Cost: 2 points).
- **Match Trigger (`match_trigger`)**: Reduces magazine reload time by **25%** on handguns (Cost: 3 points).

### 8.5 Maps

- **Proving Ground**: Compact systems-training map with mixed surfaces, a building, water, and every vehicle domain.
- **River Crossing**: Medium combined-arms battlefield with two bridges, an infantry ford, defended compounds, observation posts, armor lanes, boats, and aircraft.
- **Old Quarter**: Dense infantry map built around a central market, four enterable city blocks, alleys, surface-based navigation cues, and light transports.
- **Storm Archipelago**: Large air/naval battlefield spanning an airfield, harbor, radar island, open sea lanes, piers, aircraft, boats, and island transports.

All maps are discovered from `content/maps/`, validated at startup, and offered in the accessible post-login map menu. Each menu row reports its live player count, authored combat style and briefing, dimensions, supported vehicle roster, and vehicle domains. Pressing `Escape` during normal gameplay returns to this selector over the same authenticated connection. Map validation checks bounds, safe player spawns, walkable terrain, vehicle terrain compatibility, surface audio, ambience assets, and vehicle IDs. Destroyed authored vehicles return at their original spawn after the configured cooldown.

---

## 9. Staff Moderation & Administration

Iron Front implements a role-based moderation model with non-escalation guarantees:

### Role Hierarchy
1. **Player (`level 0`)**: Standard gameplay permissions.
2. **Moderator (`level 10`)**: Can kick, mute, warn, freeze, audio-spectate, and review incident reports.
3. **Admin (`level 20`)**: Adds temporary and permanent bans, staff teleportation (`goto`/`bring`), invisibility, staff-only chat, and ban appeals review.
4. **Owner (`level 30`)**: Full server authority including staff role assignment, permission overrides, live server updates, broadcast messages, and content publishing.

### Audio-First Spectate Mode
Because visual spectating is unhelpful for blind administrators, `/st spectate <player>` mirrors the target player's exact audio listener coordinates. Moderators hear positional audio, footsteps, combat, and environment exactly as experienced by the player under review.

### Auditing & Ban Appeals
Every staff action requires an explicit reason and is permanently recorded in the `staff_actions` database table. Banned players cannot log into the world, but their client dynamically presents a ban appeal dialog that routes directly to the `/st appeals` review queue.

---

## 10. Developer & Live-Ops Tooling

The repository includes a comprehensive suite of utilities for simulation testing, asset packaging, and live operations:

- **Cluster Server (`iron_front.server.cluster`)**: Runs an in-process simulation cluster hosting an IPC hub, gateway, and multiple zone workers:
  ```bash
  python -m iron_front.server.cluster --regions 4 --port 8765
  ```
- **Synthetic Load Tester (`tools/loadtest.py`)**: Spawns hundreds or thousands of automated bot clients over the encrypted network wire, validating boundary crossing handoffs and tick cadence:
  ```bash
  IRON_FRONT_LOADTEST_AUTH=1 python -m iron_front.server.cluster --regions 4
  PYTHONPATH=src python tools/loadtest.py --port 8765 --players 500 --seconds 60
  ```
- **Sealed Sound Archive Utility (`tools/pack_sounds.py`)**: Packs and encrypts the raw sound directory into `sounds.dat` (`IFP1` format) using keyed XOR stream ciphers:
  ```bash
  python tools/pack_sounds.py --key "your-secure-sound-key"
  ```
- **Content Validator (`tools/validate_content.py`)**: Verifies that every weapon, vehicle, and tiletype references valid audio assets:
  ```bash
  python tools/validate_content.py
  ```
- **Client Packaging Pipeline (`tools/build_client.py`)**: Builds self-contained standalone client distributions using Nuitka and generates NSIS installers:
  ```bash
  python tools/build_client.py --installer
  ```
- **GitHub Windows Release (`.github/workflows/release-client.yml`)**: Compiles the one-file client on `windows-latest`, downloads and verifies the sealed sound archive, audits the EXE/DLL/map payload, builds the NSIS installer and portable updater ZIP, signs the update manifest, and publishes every artifact to a GitHub Release. Push a tag matching `v<APP_VERSION>` or run **Build Windows client release** manually from the Actions page.
- **Web Administration (`iron_front.server.web_admin`)**: Localhost-only-by-default editor for validating, previewing, and publishing weapon, vehicle, update, and server configuration changes.
- **Public Website (`website/`)**: Responsive landing page and HTML field manual backed by a read-only live status API. It shows the MOTD, player and map populations, game information, and the latest signed download release. The standard multi-map server serves it at `http://127.0.0.1:8080` by default.

---

## 11. Configuration & Environment Variables

| Variable Name | Default Value | Description |
| :--- | :--- | :--- |
| `IRON_FRONT_DATABASE_URL` | `postgresql+asyncpg://iron_front:iron_front@localhost:5432/iron_front` | PostgreSQL connection string for persistence |
| `IRON_FRONT_CONTENT_DIR` | installed content or checkout `content/` | Override the data-driven content directory |
| `IRON_FRONT_SOUNDS_DIR`| `sounds/` | Directory containing unpacked audio files (dev mode) |
| `IRON_FRONT_SOUNDS_DAT`| `sounds.dat` | Path to sealed encrypted sound archive |
| `IRON_FRONT_PACK_KEY` | *(None)* | Encryption passphrase for opening `sounds.dat` |
| `IRON_FRONT_LANG` | `en` | UI and announcement localization language code |
| `IRON_FRONT_VISUAL_HUD`| `0` | Set to `1` to render the secondary 2D visual radar window |
| `IRON_FRONT_NO_SPLASH` | *(Unset)* | Set to `1` to skip initial FMOD audio attribution splash |
| `IRON_FRONT_UPDATE_URL`| *(Unset)* | Base URL for remote client auto-update manifests |
| `IRON_FRONT_SITE_HOST` | `127.0.0.1` | Public website listener address; set explicitly or place behind a TLS reverse proxy for public deployment |
| `IRON_FRONT_SITE_PORT` | `8080` | Public website listener port |
| `IRON_FRONT_WEBSITE_DIR` | installed website or checkout `website/` | Override the public website asset directory |
| `IRON_FRONT_MOTD` | welcome message | Message of the day displayed on the public website |
| `IRON_FRONT_GAME_DESCRIPTION` | built-in public description | Public game description displayed on the website |
| `IRON_FRONT_DOWNLOAD_URL` | *(Unset)* | Direct download fallback when no signed update manifest URL is configured |
| `IRON_FRONT_DOWNLOAD_VERSION` | current application version | Version label for the direct download fallback |
| `IRON_FRONT_DOWNLOAD_CHANGELOG` | *(Empty)* | Release summary for the direct download fallback |
| `IRON_FRONT_KEYMAP_SETTINGS` | `~/.iron_front/keymap.json` | Path where custom keybindings are persisted |
| `IRON_FRONT_AUDIO_SETTINGS` | `~/.iron_front/audio.json` | Path where audio bus volumes are persisted |
| `IRON_FRONT_CHAT_SETTINGS` | `~/.iron_front/chat_verbosity.json` | Path where chat channel mutes are persisted |
| `IRON_FRONT_TUTORIAL_SETTINGS`| `~/.iron_front/tutorial.json` | Path where onboarding tutorial progress is saved |
| `IRON_FRONT_LOADTEST_AUTH` | `0` | Set to `1` to bypass database authentication for `lt-*` load-test bots |
| `IRON_FRONT_SERVER_SIGNING_SEED` | ephemeral development identity | Server Ed25519 identity seed; production deployments must set this to 64 hex characters |
| `IRON_FRONT_SERVER_PUBKEY` | accepts presented development identity | Pinned Ed25519 server public key used by clients; production clients must set this to 64 hex characters |
| `IRON_FRONT_CONFIG_FILE` | per-machine configuration directory | Override the server settings file location |
| `IRON_FRONT_VEHICLE_RESPAWN_SECONDS` | `90` | Seconds before a destroyed authored map vehicle returns at its home spawn |

Production deployments must configure matching server signing and client public keys. Generate a seed with `python -c "from nacl.signing import SigningKey; k=SigningKey.generate(); print(k.encode().hex()); print(k.verify_key.encode().hex())"`. Network and IPC frames are size-limited and malformed oversized frames are rejected before allocation. Saved Windows client passwords are protected with the current user's DPAPI key rather than written as plaintext. Server configuration defaults to `%PROGRAMDATA%/SpacemanProductions/IronFront` on Windows and the user's XDG configuration directory elsewhere.

### GitHub release configuration

The Windows release workflow expects these repository settings:

| Setting | Kind | Purpose |
| :--- | :--- | :--- |
| `IRON_FRONT_UPDATE_SEED` | Actions secret | 64-character Ed25519 private seed whose verify key equals `RELEASE_PUBKEY` |
| `IRON_FRONT_PACK_KEY` | Actions secret | Key used to open the encrypted `sounds.dat` archive |
| `IRON_FRONT_SOUND_PACK_TAG` | Actions variable or secret | Preferred: tag of a release in this repository containing `sounds.dat` |
| `IRON_FRONT_SOUND_PACK_URL` | Actions variable or secret | Fallback direct HTTPS URL for the versioned `sounds.dat` build input |

An Ed25519 private seed cannot be recovered from its public key. If the original seed is lost,
generate a new keypair, replace `RELEASE_PUBKEY` with the printed verify key, and store the seed as
`IRON_FRONT_UPDATE_SEED`. Existing clients must receive that public-key rotation through a trusted
release before they can verify manifests signed by the replacement key. Never commit either secret.

After authentication, the server advertises every map under `content/maps/` and the client
shows an accessible map-selection menu with live population and gameplay metadata. The player
is not spawned until the server validates their selection. Returning to the selector and moving
between maps preserves the authenticated connection; there is no client-side active-map
environment variable.

---

## 12. Installation & Quickstart Guide

### Prerequisites
- **Python**: Version 3.12 (`>=3.12, <3.13`)
- **Database**: PostgreSQL 15+ (required for persistent account and stats storage)
- **Audio Drivers**: Stereo audio output or headphones (FMOD 3D spatialization operates on both)
- **Platform**: Windows recommended for native wxPython launcher shell and FMOD DLLs; Linux/macOS supported for server cluster, headless debug client, and toolchain.

### Setup Instructions

1. **Clone Repository & Install Dependencies**:
   ```bash
   git clone https://github.com/sadradaraby3233/iron-front.git
   cd iron-front
   uv sync --all-groups
   ```

2. **Database Initialization**:
   Create a PostgreSQL database and run Alembic migrations:
   ```bash
   alembic upgrade head
   ```

3. **Launch the Server Cluster**:
   ```bash
   # In-process cluster with 4 zone worker regions
   python -m iron_front.server.cluster --regions 4 --port 8765
   ```

### Vineyard Iron Front Manager

Vineyard deployments do not need root access or a separately hosted database. The interactive
manager builds PostgreSQL into the account's home directory, creates private state/config/log/
backup directories, installs Python 3.12 and the server dependencies, initializes the database,
runs migrations, and manages both services:

```bash
chmod +x scripts/ironfront-manager.sh
./scripts/ironfront-manager.sh
```

Choose **Initial setup / repair installation** on the first run. Setup installs a convenience
command at `~/.local/bin/ironfront-manager`. Reopen the menu later with:

```bash
ironfront-manager
```

The menu can start, stop, and restart the game; update it with a fast-forward-only Git pull;
follow game or PostgreSQL logs; run migrations; create, list, and restore guarded database
backups; open a database console; change the game port and worker count; and run diagnostics.
Every operation is also available as a command for automation, for example:

```bash
ironfront-manager start
ironfront-manager status
ironfront-manager backup
ironfront-manager doctor
```

The default headless-server install intentionally omits Prismatoid, pygame, and FMOD because
they are client-only dependencies. This prevents old Linux hosts from trying to compile the
Prism audio/screen-reader library. If client dependencies are explicitly needed, setup installs
a user-local CMake 3.31/Ninja toolchain and applies the CMake compatibility policy required by
Prismatoid's downloaded dependencies:

```bash
IRON_FRONT_WITH_CLIENT_DEPS=1 ./scripts/ironfront-manager.sh setup
```

4. **Launch the Game Client**:
   - **Windows GUI Shell (Recommended)**:
     ```bash
     python -m iron_front.client.main --host spacemangaming.vineyard.haus --port 5029
     ```
   - **Headless Dev / Linux Debug Client**:
     ```bash
     python -m iron_front.client.debug_stub --host spacemangaming.vineyard.haus --port 5029
     ```

5. **Starting Your First Session**:
   - Select **Register** on first launch to create an account.
   - Upon connection, the **Onboarding Coach (`F10`)** automatically introduces movement and core mechanics.
   - Use `Up Arrow` to walk, `Q`/`E` to turn, `Control` to shoot, `F4` to check your location, and `F11` to customize keybindings.

### Release verification

`uv build --wheel` produces a wheel containing every nested package, the web-admin UI, FMOD runtime DLLs, and content under `share/iron-front/content`. CI runs Ruff, the test suite (excluding the separately distributed raw sound-library check), builds the wheel, and verifies its critical payload.
