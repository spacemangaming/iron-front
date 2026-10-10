"""Live gameplay screen (pygame). wx (client/ui/) owns menus/login, where
native accessible widgets earn their keep; the actual game screen has no
meaningful widget tree for a screen reader anyway (feedback is 100%
audio/speech), and pygame's key.get_pressed() model is a much better fit
for input_loop.py's held-key polling than wx's focus/event model. Matches
ZHA's own architecture -- it mocks out wx entirely except for a handful
of specific native dialogs, with pygame owning the real game loop.

GameSession.run() is the blocking main loop (not unit-tested directly,
same as Server.run() -- verified by hand against a live server/Windows
box instead). process_message()/_handle_event()/_handle_keydown() are
the actual logic and are fully unit-testable via dependency injection
(fake engine/pool/speech/network), independent of a real pygame window.
"""

from __future__ import annotations

import logging
import math
import os
import queue
import sys
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import pygame

from iron_front.client.audio.ambience import sync_ambience
from iron_front.client.audio.engine import AudioEngine, SoundCategory
from iron_front.client.audio.pool import SoundPool
from iron_front.client.audio.positioning import ENTITY_KEY_PREFIX, sync_entity_sounds
from iron_front.client.game import preferences
from iron_front.client.game.awareness import describe_location, location_to_speech, radar_probe
from iron_front.client.game.onboarding import TutorialCoach
from iron_front.client.game.pygame_keys import held_key_names, key_name_for_event
from iron_front.client.speech.tts import Priority, SpeechEngine
from iron_front.client.ui.input_loop import intent_for_key_press, move_intent_for_held_keys
from iron_front.client.ui.keymap import DEFAULT_BINDINGS, Action, KeyMap
from iron_front.client.ui.visual_hud import visual_hud_enabled
from iron_front.common.audio_settings import VOLUME_STEP, AudioVerbosity
from iron_front.common.chat import (
    CHAT_CHANNELS,
    DEFAULT_CHANNEL,
    LANGUAGE_CHANNELS,
    ChatVerbosity,
)
from iron_front.common.crypto import SecureChannel, read_secure_message, send_secure_message
from iron_front.common.i18n import IDENTITY, LanguageTable
from iron_front.common.mapformat import MapData
from iron_front.common.protocol import Announce, Intent, StateDelta
from iron_front.common.smoke import occlusion_between
from iron_front.common.soundmap import SoundRegistry
from iron_front.common.soundpack import PACK_URI_PREFIX, SoundPack

# Same reasoning as map_data below: the weapon roster is shared static
# content, read directly off disk rather than synced over the network,
# so the weapon-select list (Action.WEAPON_SELECT) knows every id/name
# without a round trip. ContentRegistry/WeaponConfig are pure data +
# disk I/O (no asyncio/DB/socket deps), so importing them here doesn't
# pull anything server-only into the client.
from iron_front.server.combat.behavior import WeaponBehavior, behavior_for
from iron_front.server.combat.weapon import WeaponConfig
from iron_front.server.content.loader import (
    DEFAULT_CONTENT_DIR,
    ContentRegistry,
    Loadout,
)
from iron_front.server.vehicle import VehicleConfig

log = logging.getLogger("iron_front.client.game.session")

MOVE_SEND_HZ = 20
FRAME_RATE = 60
WINDOW_SIZE = (480, 240)

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_SOUNDS_DIR = REPO_ROOT / "sounds"
SOUNDS_DIR = Path(os.environ.get("IRON_FRONT_SOUNDS_DIR", DEFAULT_SOUNDS_DIR))
"""Raw sound assets aren't packed yet (README §7a) -- loaded directly
from this directory by filename for now."""


LOW_HEALTH_THRESHOLD = 25.0

ENGINE_VOLUME = 0.45
"""Flat multiplier on a vehicle's engine loop. Its 3D position always
coincides with the vehicle's own -- an occupant is always AT the emitter,
inside SoundCategory.MOVEMENT's min_distance, so rolloff never attenuates
it for the very player who hears it loudest. Complaint (2026-09-12): the
tank's idle loop at full channel volume was uncomfortably loud to ride;
this is a flat per-vehicle cut, not a rolloff change, since rolloff can't
help a sound whose source and listener are the same point."""


def _focus_game_window() -> None:
    """Give pygame keyboard focus after the wx map selector closes.

    Windows can leave focus on the now-hidden wx frame when pygame creates
    its separate SDL window. In that state the game loop runs normally but
    receives no keyboard input, which feels exactly like a frozen player.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        window = pygame.display.get_wm_info().get("window")
        if not window:
            return
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        foreground = user32.GetForegroundWindow()
        current_thread = kernel32.GetCurrentThreadId()
        foreground_thread = user32.GetWindowThreadProcessId(foreground, None)
        attached = bool(
            foreground
            and foreground_thread
            and foreground_thread != current_thread
            and user32.AttachThreadInput(current_thread, foreground_thread, True)
        )
        try:
            # Windows normally refuses SetForegroundWindow when focus belongs
            # to a different GUI thread. Temporarily joining that thread's
            # input queue makes this an explicit focus handoff rather than a
            # prohibited background focus steal.
            user32.ShowWindow(window, 9)  # SW_RESTORE
            user32.BringWindowToTop(window)
            user32.SetForegroundWindow(window)
            user32.SetActiveWindow(window)
            user32.SetFocus(window)
        finally:
            if attached:
                user32.AttachThreadInput(current_thread, foreground_thread, False)
    except (AttributeError, OSError):
        log.warning("could not focus the gameplay window", exc_info=True)


ENGINE_PITCH_IDLE = 1.0
ENGINE_PITCH_MOVING_MAX = 1.3
"""Engine pitch scales with how fast a vehicle is actually covering
ground, relative to its own top speed (VehicleConfig.speed) -- README's
audio-first design means speed has to be heard, not read off a HUD that
doesn't exist here. 1.3 is a noticeable rise without turning the engine
loop into a chipmunk."""

IS_DEV_BUILD = not getattr(sys, "frozen", False)
"""True unless running from a PyInstaller-frozen executable (Phase 7
packaging isn't built yet, so this is always True today). Gates
dev-only conveniences -- currently just Action.SWITCH_SEAT -- that
shouldn't ship in a real client build."""


class ChatMode(StrEnum):
    """Text-entry states (README §6 chat: global/language-channeled and
    map; private messages are commands typed inside the global box, not
    a separate mode -- see _submit_compose). NONE means normal gameplay
    input; anything else steals keydown/text-input events for composing
    a message or picking a channel, same idea as a modal dialog but for
    a window with no real widget tree."""

    NONE = "none"
    COMPOSE_GLOBAL = "compose_global"
    COMPOSE_MAP = "compose_map"
    COMPOSE_SQUAD = "compose_squad"
    CHANNEL_SELECT = "channel_select"
    CHAT_SETTINGS = "chat_settings"
    REMAP_PICK = "remap_pick"  # Phase 8: browse actions, Enter to rebind
    REMAP_PRESS = "remap_press"  # Phase 8: waiting for the replacement key
    AUDIO_SETTINGS = "audio_settings"  # Phase 8: per-category FMOD bus volumes
    WEAPON_SELECT = "weapon_select"
    LOADOUT_SELECT = "loadout_select"
    SKILL_SELECT = "skill_select"
    ATTACHMENT_SELECT = "attachment_select"


_CHAT_SCOPE_SOUNDS: dict[str, str] = {
    "global": "chat.ogg",
    "map": "teammessage.ogg",
    "private": "pm.ogg",
}
CHAT_ERROR_SOUND = "error-notification-banjo-45430.ogg"

_COMPOSE_PROMPTS: dict[ChatMode, str] = {
    ChatMode.COMPOSE_GLOBAL: "Global chat, {channel} channel. Type your message, "
    "or /pm player message for a private message, or /r message to reply. "
    "Enter to send, Escape to cancel.",
    ChatMode.COMPOSE_MAP: "Map chat, everyone within 100 meters. Type your message, "
    "Enter to send, Escape to cancel.",
    ChatMode.COMPOSE_SQUAD: "Squad chat. Type your message, Enter to send, Escape to cancel.",
}


def _event_position(event: dict) -> tuple[float, float, float] | None:
    """The world position an event carries, if any. Explosions, landings
    and placements are anchored to a place rather than to an entity."""
    if "x" not in event or "y" not in event:
        return None
    return (event["x"], event["y"], event.get("z", 0.0))


@dataclass
class OwnState:
    entity_id: int
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    facing: float = 0.0
    hp: float = 100.0
    low_health_warned: bool = False
    """Tracks whether the low-health warning has already fired for the
    current dip below LOW_HEALTH_THRESHOLD -- speaks once per crossing,
    not once per hit (per-hit speech can't keep up with fast combat and
    ends up queued and lagging behind reality)."""
    vehicle_id: int | None = None
    seat: str | None = None
    """Set from the entered_vehicle/exited_vehicle events, not from the
    per-tick entity snapshot (server/entity.py's to_state() doesn't carry
    them) -- ENTER_VEHICLE's own keydown handling reads these directly to
    decide whether a press means "board" or "exit"."""


class GameSession:
    def __init__(
        self,
        network: Any,
        reader: Any,
        writer: Any,
        channel: SecureChannel,
        entity_id: int,
        start_x: float,
        start_y: float,
        start_z: float,
        keymap: KeyMap,
        speech: SpeechEngine | None,
        map_data: MapData,
        sounds_dir: Path = SOUNDS_DIR,
        sound_registry: SoundRegistry | None = None,
        weapon_registry: dict[str, WeaponConfig] | None = None,
        default_weapon_id: str = "grenner_p9",
        vehicle_registry: dict[str, VehicleConfig] | None = None,
        loadouts: dict[str, Loadout] | None = None,
        sound_pack: SoundPack | None = None,
        language_table: LanguageTable | None = None,
    ) -> None:
        self.network = network
        self.reader = reader
        self.writer = writer
        self.channel = channel
        self.own = OwnState(entity_id=entity_id, x=start_x, y=start_y, z=start_z)
        self.keymap = keymap
        self.speech = speech
        self.map_data = map_data
        self.sounds_dir = sounds_dir
        self.sound_pack = sound_pack
        """The sealed sound archive (Phase 2.7), when one is available --
        every mapped filename then plays from `ifp://<name>` through
        FMOD's file callbacks instead of from the raw sounds/ directory.
        None on dev boxes running unpacked."""
        self.sound_registry = sound_registry or SoundRegistry()
        self.weapon_registry: dict[str, WeaponConfig] = weapon_registry or {}
        self.current_weapon_id = default_weapon_id
        self._weapon_select_index = 0
        self.vehicle_registry: dict[str, VehicleConfig] = vehicle_registry or {}
        self.loadouts: dict[str, Loadout] = loadouts or {}
        self.language = language_table or IDENTITY
        self.attachment_state: dict | None = None
        """Snapshot from the server's "attachments" announce (Phase 4.5):
        the current weapon's menu rows."""
        self._attachment_select_index = 0
        self.spectating = False
        """True while the server has us borrowing another player's
        viewpoint (§5.4); Escape then stops the spectate instead of
        quitting, exactly as the server's announcement promises."""
        self.skill_state: dict | None = None
        """Snapshot from the server's "skills" announce (Phase 4.4):
        points + per-skill entries the Z menu browses locally."""
        self._skill_select_index = 0
        self._loadout_select_index = 0
        self._seen_loot: set[int] = set()
        """Loot pile ids already spoken for on this contiguous sighting
        (Phase 4.2) -- a pile is state in every delta, so without this a
        nearby crate would re-announce at 20 Hz."""
        self._footstep_sound_cache: dict[str, str] = {}
        self.entities: dict[int, dict] = {}
        self.smoke: list[dict] = []
        self.vehicles: dict[int, dict] = {}
        self._vehicle_motion: dict[int, tuple[float, float, float, float]] = {}
        """vehicle_id -> (x, y, z, monotonic time last seen), for estimating
        velocity between StateDeltas -- the protocol carries position,
        not velocity, so this is a simple displacement-over-wall-clock-time
        proxy, recomputed each time self.vehicles is replaced. Velocity
        feeds FMOD's doppler (a flyby's rising/falling pitch) as well as
        the speed-based engine pitch."""
        self._vehicle_pitch: dict[int, float] = {}
        self._vehicle_velocity: dict[int, tuple[float, float, float]] = {}
        """Estimated velocity (units/second) per vehicle, from the same
        StateDelta-to-StateDelta displacement as _vehicle_pitch."""
        self._own_motion: tuple[float, float, float, float] | None = None
        """Own (x, y, z, time) as of the last StateDelta, for estimating
        the listener's own velocity -- doppler is a *relative* velocity
        effect; flying past a stationary source in a vehicle should sound
        exactly as pitch-shifted as the source flying past you."""
        self._own_velocity: tuple[float, float, float] = (0.0, 0.0, 0.0)
        """Estimated own velocity (units/second), stationary until the
        second StateDelta gives us a displacement to diff against."""
        self.incoming: queue.Queue = queue.Queue()
        self.engine: AudioEngine | None = None
        self.pool: SoundPool | None = None
        self._running = False
        self.map_catalog: Announce | None = None
        self._switch_requested = False
        self.chat_mode: ChatMode = ChatMode.NONE
        self.chat_verbosity = ChatVerbosity()
        """Per-stream hear/hide toggles (Phase 4.6), loaded best-effort
        from disk at construction and saved on every toggle."""
        self._chat_settings_path: Path | None = None
        self._chat_settings_index = 0
        self.tutorial = TutorialCoach()
        self.audio_verbosity = AudioVerbosity()
        self._audio_settings_path: Path | None = None
        self._audio_categories: list[SoundCategory] = list(SoundCategory)
        self._audio_index = 0
        self._tutorial_path: Path | None = None
        self._keymap_path: Path | None = None
        self._remap_actions: list[Action] = list(DEFAULT_BINDINGS)
        self._remap_index = 0
        self._remap_pending: Action | None = None
        self.chat_buffer: str = ""
        self._suppress_next_text_input = False
        """The pygame.KEYDOWN that opens compose mode (e.g. "/") is
        immediately followed by a pygame.TEXTINPUT for that same
        keystroke -- without this, the trigger character itself would
        land as the first character typed."""
        self.chat_channel: str = DEFAULT_CHANNEL
        self._channel_codes: list[str] = list(LANGUAGE_CHANNELS)
        self._channel_select_index: int = 0
        self.last_pm_sender: str | None = None
        """Who /r replies to -- set from an *incoming* private message,
        never from one we sent ourselves (see _handle_announce)."""

    # -- networking -------------------------------------------------------

    def start_networking(self) -> None:
        self.network.submit(self._reader_loop())

    async def _reader_loop(self) -> None:
        while True:
            message = await read_secure_message(self.reader, self.channel)
            if message is None:
                self.incoming.put(None)
                return
            self.incoming.put(message)
            # The selector takes ownership of reading after this catalog.
            # Stop this session's background reader before that happens so
            # two coroutines never read from the same StreamReader.
            if isinstance(message, Announce) and message.kind == "map_list":
                return

    def send_intent(self, intent: Intent) -> None:
        writer = self.writer
        channel = self.channel

        async def _send() -> None:
            await send_secure_message(writer, intent, channel)

        self.network.submit(_send())
        self._tutorial_intent(intent.kind)

    def _tutorial_event(self, event: str) -> None:
        for line in self.tutorial.notify(event):
            self._speak(line, Priority.NORMAL)
        self.tutorial.save(self._tutorial_path)

    def _tutorial_key(self) -> None:
        """F10: replay the current step; once finished, restart."""
        for line in self.tutorial.replay_or_restart():
            self._speak(line, Priority.NORMAL)
        self.tutorial.save(self._tutorial_path)

    # -- key remapping (Phase 8) -----------------------------------------

    def _start_remap_pick(self) -> None:
        self.chat_mode = ChatMode.REMAP_PICK
        self._remap_index = 0
        action = self._remap_actions[0]
        self._speak(
            "Key remap. Up and down to browse actions, Enter to rebind, "
            f"Escape to cancel. {action.value} is {self.keymap.key_for_action(action)}.",
            Priority.NORMAL,
        )

    def _remap_speak_current(self) -> None:
        action = self._remap_actions[self._remap_index]
        self._speak(f"{action.value} is {self.keymap.key_for_action(action)}.", Priority.NORMAL)

    def _handle_remap_pick_key(self, pg_key: int) -> None:
        if pg_key == pygame.K_RETURN:
            self._remap_pending = self._remap_actions[self._remap_index]
            self.chat_mode = ChatMode.REMAP_PRESS
            self._speak(
                f"Press the new key for {self._remap_pending.value}. Escape cancels.",
                Priority.NORMAL,
            )
            return
        key_name = key_name_for_event(pg_key)
        if key_name is None:
            return
        if key_name == "up":
            self._remap_index = (self._remap_index - 1) % len(self._remap_actions)
            self._remap_speak_current()
        elif key_name == "down":
            self._remap_index = (self._remap_index + 1) % len(self._remap_actions)
            self._remap_speak_current()
        elif key_name == "escape":
            self.chat_mode = ChatMode.NONE
            self._speak("Key remap closed.", Priority.NORMAL)

    def _handle_remap_press_key(self, pg_key: int) -> None:
        key_name = key_name_for_event(pg_key)
        if key_name is None:
            # A key the client can't even name could never fire -- say so
            # instead of silently swallowing the press (a silent modal is
            # a trap for this playerbase).
            self._speak("That key can't be used here. Press another.", Priority.NORMAL)
            return
        pending = self._remap_pending
        assert pending is not None
        if key_name == "escape":
            self.chat_mode = ChatMode.NONE
            self._speak("Key remap cancelled.", Priority.NORMAL)
            return
        holder = self.keymap.action_for_key(key_name)
        if holder is not None and holder is not pending:
            self._speak(
                f"{key_name} is already bound to {holder.value}. "
                "Press a different key, or Escape to cancel.",
                Priority.NORMAL,
            )
            return
        self.keymap.remap(pending, key_name)
        self.keymap.save(self._keymap_path)
        self.chat_mode = ChatMode.NONE
        self._speak(f"{pending.value} is now {key_name}.", Priority.NORMAL)

    # -- audio category settings (Phase 8, F12) --------------------------

    def _start_audio_settings(self) -> None:
        self.chat_mode = ChatMode.AUDIO_SETTINGS
        self._audio_index = 0
        self._apply_audio_verbosity()
        self._speak(
            "Audio settings. Up and down to browse categories, left and "
            "right to adjust, Enter to mute or restore, Escape to save "
            "and close. " + self._audio_category_line(self._audio_categories[0]),
            Priority.NORMAL,
        )

    def _audio_category_line(self, category: SoundCategory) -> str:
        volume = self.audio_verbosity.volume_for(category.value)
        state = "muted" if volume <= 0.0 else f"{round(volume * 100)} percent"
        return f"{category.value}: {state}."

    @staticmethod
    def _spoken_volume(category: SoundCategory, volume: float) -> str:
        state = "muted" if volume <= 0 else f"{round(volume * 100)} percent"
        return f"{category.value}: {state}."

    def _apply_audio_verbosity(self) -> None:
        """Push the persisted volumes onto the FMOD buses. The engine is
        mocked in most tests, hence the getattr guard."""
        engine = getattr(self, "engine", None)
        if engine is None:
            return
        for category in self._audio_categories:
            if hasattr(engine, "set_category_volume"):
                engine.set_category_volume(
                    category, self.audio_verbosity.volume_for(category.value)
                )

    def _handle_audio_settings_key(self, pg_key: int) -> None:
        if pg_key == pygame.K_RETURN:
            category = self._audio_categories[self._audio_index]
            volume = self.audio_verbosity.toggle_mute(category.value)
            self._apply_audio_verbosity()
            self._speak(
                f"{category.value}: {'muted' if volume <= 0 else 'unmuted'}.",
                Priority.NORMAL,
            )
            return
        key_name = key_name_for_event(pg_key)
        if key_name is None:
            return
        category = self._audio_categories[self._audio_index]
        if key_name == "up":
            self._audio_index = (self._audio_index - 1) % len(self._audio_categories)
            self._speak(
                self._audio_category_line(self._audio_categories[self._audio_index]),
                Priority.NORMAL,
            )
        elif key_name == "down":
            self._audio_index = (self._audio_index + 1) % len(self._audio_categories)
            self._speak(
                self._audio_category_line(self._audio_categories[self._audio_index]),
                Priority.NORMAL,
            )
        elif key_name == "left":
            volume = self.audio_verbosity.adjust(category.value, -VOLUME_STEP)
            self._apply_audio_verbosity()
            self._speak(self._spoken_volume(category, volume), Priority.NORMAL)
        elif key_name == "right":
            volume = self.audio_verbosity.adjust(category.value, VOLUME_STEP)
            self._apply_audio_verbosity()
            self._speak(self._spoken_volume(category, volume), Priority.NORMAL)
        elif key_name == "escape":
            self.chat_mode = ChatMode.NONE
            self.audio_verbosity.save(self._audio_settings_path)
            self._speak("Audio settings saved.", Priority.NORMAL)

    def _tutorial_intent(self, intent_kind: str) -> None:
        """The coach advances on the same intents the game sends -- the
        tutorial completes when the server would have seen the action."""
        event = {"move": "move", "turn": "turn", "fire": "fire"}.get(intent_kind)
        if event is None:
            return
        for line in self.tutorial.notify(event):
            self._speak(line, Priority.NORMAL)
        self.tutorial.save(self._tutorial_path)

    # -- message handling (pure-ish: only touches engine/pool/speech,
    # all injectable, no pygame/socket calls -- fully unit-testable) -----

    def process_message(self, message: StateDelta | Announce | Intent) -> None:
        if isinstance(message, StateDelta):
            # 3.5: deltas are change-tracked -- merge rather than
            # replace, and drop what the server names as out of range.
            self.entities.update({e["id"]: e for e in message.entities})
            for removed_id in message.removed:
                self.entities.pop(removed_id, None)
            self.smoke = message.smoke
            self.vehicles = {v["id"]: v for v in message.vehicles}
            self._update_vehicle_engine_pitch()
            self._announce_loot_in_range(message.loot)
            own = self.entities.get(self.own.entity_id)
            if own is not None:
                now = time.monotonic()
                if self._own_motion is not None:
                    prev_x, prev_y, prev_z, prev_t = self._own_motion
                    dt = max(now - prev_t, 1e-6)
                    self._own_velocity = (
                        (own["x"] - prev_x) / dt,
                        (own["y"] - prev_y) / dt,
                        (own["z"] - prev_z) / dt,
                    )
                self._own_motion = (own["x"], own["y"], own["z"], now)
                self.own.x, self.own.y, self.own.z = own["x"], own["y"], own["z"]
                self.own.facing = own["facing"]
                self.own.hp = own["hp"]
                if own["hp"] > LOW_HEALTH_THRESHOLD:
                    self.own.low_health_warned = False
            for event in message.events:
                self._handle_event(event)
        elif isinstance(message, Announce):
            if message.kind == "map_list":
                self.map_catalog = message
                self._running = False
                return
            self._handle_announce(message)

    def _handle_event(self, event: dict) -> None:
        etype = event.get("type")
        if etype == "footstep":
            self._play_footstep(event)
        elif etype == "shot_fired":
            self._play_gunshot(event)
        elif etype == "projectile_spawned":
            self._play_weapon_event(event, "throw", SoundCategory.COMBAT)
        elif etype in ("projectile_landed", "projectile_expired"):
            self._play_weapon_event(event, "land", SoundCategory.COMBAT)
        elif etype == "deployable_placed":
            self._play_weapon_event(event, "deploy", SoundCategory.COMBAT)
        elif etype == "explosion":
            self._play_explosion(event)
        elif etype == "entered_vehicle":
            self._handle_entered_vehicle(event)
        elif etype == "exited_vehicle":
            self._handle_exited_vehicle(event)
        elif etype == "switched_seat":
            self._handle_switched_seat(event)
        elif etype == "vehicle_destroyed":
            self._handle_vehicle_destroyed(event)
        elif etype == "vehicle_respawned":
            config = self.vehicle_registry.get(str(event.get("vehicle_type", "")))
            name = config.display_name if config is not None else "Vehicle"
            self._speak(f"{name} is available again.", Priority.NORMAL)
        elif etype == "took_off":
            self._handle_took_off(event)
        elif etype == "landed":
            self._handle_landed(event)
        elif etype == "stunned":
            self._handle_stunned(event)
        elif etype == "resupplied":
            self._handle_resupplied(event)
        elif etype == "weapon_empty":
            self._handle_weapon_empty(event)
        elif etype == "reload_started":
            self._handle_reload_started(event)
        elif etype == "reload_finished":
            self._handle_reload_finished(event)
        elif etype == "damage":
            self._handle_damage(event)
        elif etype == "death":
            self._handle_death(event)
        elif etype == "respawn" and event.get("entity_id") == self.own.entity_id:
            self._speak("You have respawned.", Priority.COMBAT)

    def _play_positioned_one_shot(
        self,
        path: str | Path,
        category: SoundCategory,
        position: tuple[float, float, float],
        label: str,
    ) -> None:
        if self.engine is None:
            return
        try:
            channel = self.engine.play(str(path), category, position=position, loop=False)
            self._apply_smoke_occlusion(channel, position)
        except Exception:
            # Content pipeline (README §7/§7a) isn't built yet -- not every
            # sound key resolves to a real file on disk. Missing/bad audio
            # shouldn't crash the game.
            log.warning("could not play %s sound (%s)", label, path, exc_info=True)

    def _play_footstep(self, event: dict) -> None:
        entity = self.entities.get(event.get("entity_id"))
        if entity is None:
            return
        tiletype = event.get("tiletype") or "default"
        # Resolved once per tiletype and reused from then on -- picking a
        # fresh random variant every single step (the content library has
        # several per surface) read as the ground itself changing type
        # underfoot, which is actively misleading feedback for a player
        # navigating by ear. One consistent sound per surface for the
        # session instead (reported live 2026-08-23).
        filename = self._footstep_sound_cache.get(tiletype)
        if filename is None:
            filename = self.sound_registry.resolve_footstep(tiletype)
            if filename is not None:
                self._footstep_sound_cache[tiletype] = filename
        if filename is None:
            log.warning("no footstep sound mapped for tiletype %r", tiletype)
            return
        self._play_positioned_one_shot(
            self._sound_path(filename),
            SoundCategory.MOVEMENT,
            (entity["x"], entity["y"], entity["z"]),
            "footstep",
        )

    SILENCED_GUNSHOT_RANGE = 15.0
    """World units -- mirrors the server's SILENCED_HEARING_RANGE: a
    suppressed shot simply isn't heard beyond whisper distance. For an
    audio-first game, culling the sound IS culling the knowledge."""

    def _play_gunshot(self, event: dict) -> None:
        shooter = self.entities.get(event.get("entity_id"))
        if shooter is None:
            return
        if event.get("silenced"):
            import math as _math

            distance = _math.hypot(shooter["x"] - self.own.x, shooter["y"] - self.own.y)
            if distance > self.SILENCED_GUNSHOT_RANGE:
                return
        weapon_id = event.get("weapon_id") or "default"
        filename = self.sound_registry.resolve_weapon_fire(weapon_id)
        if filename is None:
            log.warning("no fire sound mapped for weapon_id %r", weapon_id)
            return
        self._play_positioned_one_shot(
            self._sound_path(filename),
            SoundCategory.COMBAT,
            (shooter["x"], shooter["y"], shooter["z"]),
            "gunshot",
        )

    def _apply_smoke_occlusion(self, channel: Any, position: tuple[float, float, float]) -> None:
        """Muffle a sound by however much smoke sits between it and the
        listener. Never total -- see common/smoke.py for why."""
        if not self.smoke or channel is None:
            return
        amount = occlusion_between((self.own.x, self.own.y, self.own.z), position, self.smoke)
        if amount <= 0:
            return
        try:
            self.engine.set_occlusion(channel, amount)
        except Exception:
            log.debug("could not apply smoke occlusion", exc_info=True)

    def _play_weapon_event(self, event: dict, key: str, category: SoundCategory) -> None:
        """Play a weapon sound at wherever the event happened.

        Position comes from the event itself rather than from an entity:
        a grenade landing or a mine going off isn't anchored to whoever
        threw it, and by the time it matters that player may be nowhere
        near it.
        """
        position = _event_position(event)
        if position is None:
            return
        weapon_id = event.get("weapon_id") or "default"
        filename = self.sound_registry.resolve_weapon_sound(weapon_id, key)
        if filename is None:
            log.warning("no %s sound mapped for weapon_id %r", key, weapon_id)
            return
        self._play_positioned_one_shot(
            self._sound_path(filename), category, position, f"weapon {key}"
        )

    def _play_explosion(self, event: dict) -> None:
        """Explosions get a near and a far variant.

        Outside the blast an explosion should read as a distant boom, not
        as the same close-up sample played quietly -- distance is one of
        the few cues available for judging whether a blast was a threat
        to you, so it has to survive attenuation.
        """
        position = _event_position(event)
        if position is None:
            return
        distance = math.dist((self.own.x, self.own.y, self.own.z), position)
        radius = event.get("radius", 0.0) or 0.0
        key = "explode" if distance <= radius else "explode_far"

        weapon_id = event.get("weapon_id") or "default"
        filename = self.sound_registry.resolve_weapon_sound(weapon_id, key)
        if filename is None and key == "explode_far":
            filename = self.sound_registry.resolve_weapon_sound(weapon_id, "explode")
        if filename is None:
            log.warning("no explosion sound mapped for weapon_id %r", weapon_id)
            return
        self._play_positioned_one_shot(
            self._sound_path(filename), SoundCategory.COMBAT, position, "explosion"
        )

    def _vehicle_label(self, vehicle_type: str) -> str:
        config = self.vehicle_registry.get(vehicle_type)
        return config.display_name if config is not None else vehicle_type

    def _handle_entered_vehicle(self, event: dict) -> None:
        if event.get("entity_id") != self.own.entity_id:
            return
        self.own.vehicle_id = event.get("vehicle_id")
        self.own.seat = event.get("seat")
        label = self._vehicle_label(event.get("vehicle_type") or "")
        self._speak(f"Boarded {label} as {self.own.seat}.", Priority.NORMAL)

    def _handle_exited_vehicle(self, event: dict) -> None:
        if event.get("entity_id") != self.own.entity_id:
            return
        self.own.vehicle_id = None
        self.own.seat = None
        self._speak("Exited the vehicle.", Priority.NORMAL)

    def _handle_switched_seat(self, event: dict) -> None:
        if event.get("entity_id") != self.own.entity_id:
            return
        self.own.seat = event.get("seat")
        self._speak(f"Switched to {self.own.seat}.", Priority.NORMAL)

    def _handle_vehicle_destroyed(self, event: dict) -> None:
        """Everyone hears this, positioned -- not just whoever was riding
        (they get ejected server-side and a normal exited_vehicle/damage
        sequence besides). It's audible proof a vehicle is gone, the same
        way an explosion is audible proof something blew up."""
        vehicle_type = event.get("vehicle_type") or "default"
        filename = self.sound_registry.resolve_vehicle_sound(vehicle_type, "destroyed")
        position = _event_position(event)
        if filename is None or position is None:
            return
        self._play_positioned_one_shot(
            self._sound_path(filename), SoundCategory.VEHICLE, position, "vehicle destroyed"
        )

    def _handle_took_off(self, event: dict) -> None:
        """Two audiences. Nearby players get the positioned `start` sound
        a vehicle maps for takeoff (the rotor spinning up from idle is
        the everyone-else cue; most vehicles have no distinct asset, so
        the mapping is optional). Occupants additionally get it *said* --
        a pilot can't see the wheels leave the ground, and engine pitch
        at takeoff is a gradual change, not a statement. For a fixed-wing
        the announcement doubles as the handoff cue: from here on the
        aircraft flies itself forward and the keys that matter are climb
        and turn."""
        position = _event_position(event)
        filename = self.sound_registry.resolve_vehicle_sound(
            self._vehicle_type_of(event.get("vehicle_id")), "start"
        )
        if filename is not None and position is not None:
            self._play_positioned_one_shot(
                self._sound_path(filename), SoundCategory.VEHICLE, position, "vehicle takeoff"
            )
        if event.get("vehicle_id") != self.own.vehicle_id:
            return
        self._speak("Airborne.", Priority.NORMAL)

    def _vehicle_type_of(self, vehicle_id: int | None) -> str:
        vehicle = self.vehicles.get(vehicle_id) if vehicle_id is not None else None
        return (vehicle or {}).get("vehicle_type") or "default"

    def _handle_landed(self, event: dict) -> None:
        if event.get("vehicle_id") != self.own.vehicle_id:
            return
        self._speak("Landed.", Priority.NORMAL)

    def _update_vehicle_engine_pitch(self) -> None:
        """Recompute each known vehicle's engine pitch and velocity from
        how far it moved since the last StateDelta, relative to its own
        top speed -- called once per StateDelta (not once per frame:
        between two StateDeltas self.vehicles doesn't change, so a
        per-frame version would see near-zero elapsed distance and
        flicker back to idle)."""
        now = time.monotonic()
        new_motion: dict[int, tuple[float, float, float, float]] = {}
        new_pitch: dict[int, float] = {}
        new_velocity: dict[int, tuple[float, float, float]] = {}
        for vehicle_id, vehicle in self.vehicles.items():
            fraction = 0.0
            velocity = (0.0, 0.0, 0.0)
            prev = self._vehicle_motion.get(vehicle_id)
            if prev is not None:
                prev_x, prev_y, prev_z, prev_t = prev
                dt = max(now - prev_t, 1e-6)
                displacement = (
                    (vehicle["x"] - prev_x) / dt,
                    (vehicle["y"] - prev_y) / dt,
                    (vehicle["z"] - prev_z) / dt,
                )
                velocity = displacement
                distance = math.dist((prev_x, prev_y), (vehicle["x"], vehicle["y"]))
                config = self.vehicle_registry.get(vehicle.get("vehicle_type") or "")
                max_speed = config.speed if config is not None else 0.0
                if max_speed > 0:
                    fraction = min(1.0, (distance / dt) / max_speed)
            new_pitch[vehicle_id] = ENGINE_PITCH_IDLE + fraction * (
                ENGINE_PITCH_MOVING_MAX - ENGINE_PITCH_IDLE
            )
            new_velocity[vehicle_id] = velocity
            new_motion[vehicle_id] = (vehicle["x"], vehicle["y"], vehicle["z"], now)
        self._vehicle_motion = new_motion
        self._vehicle_pitch = new_pitch
        self._vehicle_velocity = new_velocity

    def _sound_for_vehicle(self, vehicle: dict) -> tuple[str, SoundCategory] | None:
        """The continuous engine loop for one vehicle, or None for
        silence (a destroyed vehicle's engine has stopped)."""
        if vehicle.get("destroyed"):
            return None
        filename = self.sound_registry.resolve_vehicle_sound(
            vehicle.get("vehicle_type") or "", "engine"
        )
        if filename is None:
            return None
        return self._sound_path(filename), SoundCategory.VEHICLE

    def _sound_path(self, filename: str) -> str:
        """Where a mapped sound filename plays from. Either the packed
        archive (Phase 2.7 -- an in-memory seal, never unpacked to disk)
        or the raw sounds/ directory when no pack is available (dev boxes;
        the library isn't shipped raw)."""
        if self.sound_pack is not None:
            return f"{PACK_URI_PREFIX}{filename}"
        return str(self.sounds_dir / filename)

    def _handle_stunned(self, event: dict) -> None:
        """A flash-stun has to be *heard*, not seen.

        The sighted version of this effect is a white screen; here the
        equivalent is a disorienting ring plus an explicit announcement,
        because a player whose inputs have stopped working with no
        explanation would reasonably assume the game had frozen.
        """
        if event.get("entity_id") != self.own.entity_id:
            return
        filename = self.sound_registry.resolve_weapon_sound(
            event.get("weapon_id") or "default", "stun"
        )
        if filename is not None:
            self._play_ui_one_shot(filename, "stun")
        seconds = round(event.get("duration_ms", 0) / 1000)
        self._speak(f"Stunned for {seconds} seconds!", Priority.COMBAT)

    def _handle_resupplied(self, event: dict) -> None:
        if event.get("entity_id") != self.own.entity_id:
            return
        filename = self.sound_registry.resolve_weapon_sound(
            event.get("weapon_id") or "default", "resupply"
        )
        if filename is None:
            filename = self.sound_registry.resolve_weapon_sound("_default", "resupply")
        if filename is not None:
            self._play_ui_one_shot(filename, "resupply")

    def _handle_weapon_empty(self, event: dict) -> None:
        """Dry-fire. Only our own is worth a cue -- someone else's empty
        click is noise, and speaking it would compete with the sounds
        that actually matter."""
        if event.get("entity_id") != self.own.entity_id:
            return
        weapon_id = event.get("weapon_id") or "default"
        filename = self.sound_registry.resolve_weapon_sound(weapon_id, "empty")
        if filename is not None:
            self._play_ui_one_shot(filename, "weapon empty")
        else:
            self._speak("Empty. Reload.", Priority.COMBAT)

    def _handle_reload_started(self, event: dict) -> None:
        if event.get("entity_id") != self.own.entity_id:
            # Someone else reloading is tactically useful *and*
            # positional -- it says where they are and that they're
            # briefly harmless.
            self._play_weapon_event(event, "reload", SoundCategory.COMBAT)
            return
        weapon_id = event.get("weapon_id") or "default"
        filename = self.sound_registry.resolve_weapon_sound(weapon_id, "reload")
        if filename is not None:
            self._play_ui_one_shot(filename, "reload")
        self._speak("Reloading.", Priority.COMBAT)

    def _handle_reload_finished(self, event: dict) -> None:
        """Only our own completion is announced -- it's the cue that says
        you can shoot again, which you otherwise have to time in your
        head."""
        if event.get("entity_id") != self.own.entity_id:
            return
        ammo = event.get("ammo")
        self._speak(f"Reloaded, {ammo} rounds." if ammo else "Reloaded.", Priority.COMBAT)

    def _handle_damage(self, event: dict) -> None:
        if event.get("entity_id") == self.own.entity_id:
            # A spoken sentence per hit can't keep up with fast combat --
            # it queues up and ends up narrating stale HP well after the
            # fact. A quick non-positional "hurt" cue instead; a low-health
            # warning (README §6) still speaks, but only once per dip below
            # the threshold, not once per hit.
            self._play_ui_one_shot("tristanvoice1.ogg", "hurt")
            hp = event.get("hp", self.own.hp)
            if hp <= LOW_HEALTH_THRESHOLD and not self.own.low_health_warned:
                self.own.low_health_warned = True
                self._speak("Low health!", Priority.COMBAT)
        elif event.get("shooter_id") == self.own.entity_id:
            # non-positional hit-confirmation cue -- lets the UI category's
            # verbosity toggle mute it independently of combat SFX volume
            self._play_ui_one_shot("ballisticshield_bf01_gadgets_hit_markers_01.wav", "hitmarker")

    def _play_ui_one_shot(self, filename: str, label: str) -> None:
        if self.engine is None:
            return
        try:
            self.engine.play(self._sound_path(filename), SoundCategory.UI, loop=False)
        except Exception:
            log.warning("could not play %s sound", label, exc_info=True)

    def _handle_death(self, event: dict) -> None:
        entity_id = event.get("entity_id")
        killer_id = event.get("killer_id")
        if (
            entity_id != self.own.entity_id
            and killer_id != self.own.entity_id
            and not self.chat_verbosity.hears("kill_feed")
        ):
            # Muting the feed mutes *other people's* deaths; your own
            # death and your own kills always speak (Phase 4.6).
            return
        if entity_id == self.own.entity_id:
            self._speak("You were eliminated.", Priority.COMBAT)
        elif killer_id == self.own.entity_id:
            self._speak("Target eliminated.", Priority.COMBAT)
        else:
            self._speak(f"Entity {entity_id} was eliminated.", Priority.COMBAT)

    LOOT_NOTICE_RANGE = 15.0
    """World units. A pile speaks once when it first enters this radius --
    matched to the movement-bus rolloff, so loot is exactly as audible as
    a footstep would be at the same distance."""

    def _announce_loot_in_range(self, loot: list[dict]) -> None:
        near_ids: set[int] = set()
        for pile in loot:
            pile_id = pile["loot_id"]
            distance = math.hypot(pile["x"] - self.own.x, pile["y"] - self.own.y)
            if distance > self.LOOT_NOTICE_RANGE:
                continue
            near_ids.add(pile_id)
            if pile_id in self._seen_loot:
                continue
            self._seen_loot.add(pile_id)
            label = self._weapon_label(pile["item"])
            self._speak(f"Supplies nearby: {label} x{pile['amount']}, {distance:.0f} meters.")
        # A pile that left the delta (picked up or walked away from)
        # forgets its announcement, so coming back re-cues it.
        self._seen_loot &= {p["loot_id"] for p in loot}

    def _handle_announce(self, announce: Announce) -> None:
        if announce.kind == "chat":
            scope = announce.data.get("scope", "global")
            if not self.chat_verbosity.hears(scope):
                return  # muted stream: no speech, no cue (Phase 4.6)
            sound = _CHAT_SCOPE_SOUNDS.get(scope)
            if sound is not None:
                self._play_ui_one_shot(sound, "chat")
            if (
                announce.data.get("scope") == "private"
                and "target" not in announce.data  # not our own sent-message echo
            ):
                self.last_pm_sender = announce.data.get("sender")
            self._speak(announce.text, Priority.NORMAL)
        elif announce.kind == "chat_error":
            self._play_ui_one_shot(CHAT_ERROR_SOUND, "chat_error")
            self._speak(announce.text, Priority.NORMAL)
        elif announce.kind == "attachment_error" and self.chat_mode is ChatMode.ATTACHMENT_SELECT:
            # Same rule as the skill menu: a refusal while the menu is
            # open closes it -- a menu with nothing to select is a trap.
            self.chat_mode = ChatMode.NONE
            self._speak(announce.text, Priority.NORMAL)
        elif announce.kind == "skill_error" and self.chat_mode is ChatMode.SKILL_SELECT:
            # A refusal while the menu is open (tree off, unknown skill)
            # closes it -- a menu with nothing to select is a trap.
            self.chat_mode = ChatMode.NONE
            self._speak(announce.text, Priority.NORMAL)
        elif announce.kind == "server_restart":
            self._speak(announce.text, Priority.COMBAT)
            if announce.data.get("restart_client", True):
                self._running = False
                from iron_front.common.release import relaunch_process

                relaunch_process()
        elif announce.kind in (
            "auth_error",
            "online_players",
            "server_uptime",
            "stats",
            "leaderboard",
            "rank_up",
            "squad",
            "squad_error",
            "squad_status",
            "loadout",
            "inventory",
            "skill",
            "skill_error",
            "attachment",
            "attachment_error",
            "staff",
            "staff_error",
            "banned",
        ):
            if announce.kind == "staff":
                # Escape-to-stop-spectate needs client-side state: the
                # server's "Spectating <name>. Escape to stop." / "Spectating
                # stopped." announcements carry it.
                if announce.text.startswith("Spectating ") and not announce.text.startswith(
                    "Spectating stopped"
                ):
                    self.spectating = True
                elif announce.text == "Spectating stopped.":
                    self.spectating = False
            self._speak(announce.text, Priority.NORMAL)
        elif announce.kind == "attachments":
            self.attachment_state = announce.data or {}
            if self.chat_mode is ChatMode.ATTACHMENT_SELECT:
                self._speak(f"{announce.text} Arrows to browse, Enter to attach, Escape to close.")
                self._speak_attachment_row()
            else:
                self._speak(announce.text, Priority.NORMAL)
        elif announce.kind == "skills":
            self.skill_state = announce.data or {}
            if self.chat_mode is ChatMode.SKILL_SELECT:
                self._speak_skill_row(prompt=True)
            else:
                self._speak(announce.text, Priority.NORMAL)
        elif announce.kind == "pong":
            sent_at = announce.data.get("sent_at")
            if sent_at is None:
                return
            rtt_ms = (time.monotonic() - sent_at) * 1000
            self._speak(f"Ping: {rtt_ms:.0f} milliseconds.", Priority.NORMAL)

    def _speak(self, text: str, priority: Priority = Priority.NORMAL) -> None:
        if self.speech is not None:
            self.speech.output(self.language.translate(text), priority=priority)

    # -- input --------------------------------------------------------

    def handle_keydown(self, pg_key: int) -> None:
        if self.chat_mode is ChatMode.CHANNEL_SELECT:
            self._handle_channel_select_key(pg_key)
            return
        if self.chat_mode is ChatMode.CHAT_SETTINGS:
            self._handle_chat_settings_key(pg_key)
            return
        if self.chat_mode is ChatMode.WEAPON_SELECT:
            self._handle_weapon_select_key(pg_key)
            return
        if self.chat_mode is ChatMode.LOADOUT_SELECT:
            self._handle_loadout_select_key(pg_key)
            return
        if self.chat_mode is ChatMode.SKILL_SELECT:
            self._handle_skill_select_key(pg_key)
            return
        if self.chat_mode is ChatMode.ATTACHMENT_SELECT:
            self._handle_attachment_select_key(pg_key)
            return
        if self.chat_mode is ChatMode.REMAP_PICK:
            self._handle_remap_pick_key(pg_key)
            return
        if self.chat_mode is ChatMode.REMAP_PRESS:
            self._handle_remap_press_key(pg_key)
            return
        if self.chat_mode is ChatMode.AUDIO_SETTINGS:
            self._handle_audio_settings_key(pg_key)
            return
        if self.chat_mode is not ChatMode.NONE:
            self._handle_compose_key(pg_key)
            return

        key_name = key_name_for_event(pg_key)
        if key_name is None:
            return
        action = self.keymap.action_for_key(key_name)

        if action is Action.MENU:
            if self.spectating:
                # The server told us "Escape to stop": while spectating,
                # Escape ends the spectate instead of quitting the game.
                self.spectating = False
                self.send_intent(Intent(kind="staff", data={"action": "spectate", "stop": True}))
                return
            if not self._switch_requested:
                self._switch_requested = True
                self._speak("Returning to map selection.", Priority.NORMAL)
                self.send_intent(Intent(kind="leave_map"))
            return
        if action is Action.WHERE_AM_I:
            info = describe_location(
                self.map_data, self.own.x, self.own.y, self.own.z, self.own.facing
            )
            self._speak(location_to_speech(info))
            self._tutorial_event("where")
            return
        if action is Action.RADAR_PROBE:
            result = radar_probe(self.map_data, self.own.x, self.own.y, self.own.facing)
            if result.hit:
                self._speak(f"{result.tiletype}, {result.distance} meters")
            else:
                self._speak("Nothing in range.")
            self._tutorial_event("radar")
            return
        if action is Action.TUTORIAL:
            self._tutorial_key()
            return
        if action is Action.REMAP:
            self._start_remap_pick()
            return
        if action is Action.AUDIO_SETTINGS:
            self._start_audio_settings()
            return
        if action is Action.CHAT_GLOBAL:
            self._start_compose(ChatMode.COMPOSE_GLOBAL)
            return
        if action is Action.CHAT_LOCAL:
            self._start_compose(ChatMode.COMPOSE_MAP)
            return
        if action is Action.CHANNEL_SELECT:
            self._start_channel_select()
            return
        if action is Action.CHAT_SETTINGS:
            self._start_chat_settings()
            return
        if action is Action.ONLINE_PLAYERS:
            self.send_intent(Intent(kind="online_players"))
            return
        if action is Action.SERVER_UPTIME:
            self.send_intent(Intent(kind="server_uptime"))
            return
        if action is Action.MY_STATS:
            self.send_intent(Intent(kind="stats"))
            return
        if action is Action.LEADERBOARD:
            self.send_intent(Intent(kind="leaderboard"))
            return
        if action is Action.SQUAD_CHAT:
            self._start_compose(ChatMode.COMPOSE_SQUAD)
            return
        if action is Action.SQUAD_STATUS:
            self.send_intent(Intent(kind="squad", data={"action": "status"}))
            return
        if action is Action.SQUAD_ACCEPT:
            self.send_intent(Intent(kind="squad", data={"action": "accept"}))
            return
        if action is Action.SQUAD_DECLINE:
            self.send_intent(Intent(kind="squad", data={"action": "decline"}))
            return
        if action is Action.PING:
            self.send_intent(Intent(kind="ping", data={"sent_at": time.monotonic()}))
            return
        if action is Action.WEAPON_SELECT:
            self._start_weapon_select()
            return
        if action is Action.LOADOUT_SELECT:
            self._start_loadout_select()
            return
        if action is Action.INVENTORY:
            self.send_intent(Intent(kind="inventory"))
            return
        if action is Action.SKILLS:
            self._open_skill_menu()
            return
        if action is Action.ATTACHMENTS:
            self._open_attachment_menu()
            return
        if action is Action.THROW:
            self._handle_throw_key()
            return
        if action is Action.ENTER_VEHICLE:
            self._handle_enter_vehicle_key()
            return
        if action is Action.SWITCH_SEAT:
            if IS_DEV_BUILD:
                self._handle_switch_seat_key()
            return

        movement_intent = move_intent_for_held_keys({key_name}, self.keymap, self.own.facing)
        if movement_intent is not None:
            self.send_intent(movement_intent)
            return

        intent = intent_for_key_press(key_name, self.keymap, self.own.facing)
        if intent is not None:
            self.send_intent(intent)

    def poll_and_send_movement(self, pressed: Any) -> None:
        if self.chat_mode is not ChatMode.NONE:
            return  # composing/selecting steals input; hold position meanwhile
        held = held_key_names(pressed)
        intent = move_intent_for_held_keys(held, self.keymap, self.own.facing)
        if intent is not None:
            self.send_intent(intent)

    # -- chat/status (Phase 1.13) ------------------------------------

    def handle_text_input(self, text: str) -> None:
        """Route a pygame.TEXTINPUT event's unicode text into the active
        compose buffer, echoing each chunk back as speech -- there's no
        visible text field for a screen reader to read from otherwise."""
        if self.chat_mode in (ChatMode.NONE, ChatMode.CHANNEL_SELECT, ChatMode.WEAPON_SELECT):
            return
        if self._suppress_next_text_input:
            self._suppress_next_text_input = False
            return
        self.chat_buffer += text
        self._speak(text, Priority.AMBIENT)

    def _start_compose(self, mode: ChatMode) -> None:
        self.chat_mode = mode
        self.chat_buffer = ""
        self._suppress_next_text_input = True
        prompt = _COMPOSE_PROMPTS[mode].format(channel=LANGUAGE_CHANNELS[self.chat_channel])
        self._speak(prompt, Priority.NORMAL)

    def _handle_compose_key(self, pg_key: int) -> None:
        if pg_key == pygame.K_ESCAPE:
            self.chat_mode = ChatMode.NONE
            self.chat_buffer = ""
            self._speak("Cancelled.")
        elif pg_key == pygame.K_RETURN:
            self._submit_compose()
        elif pg_key == pygame.K_BACKSPACE:
            self.chat_buffer = self.chat_buffer[:-1]

    def _submit_compose(self) -> None:
        mode = self.chat_mode
        text = self.chat_buffer.strip()
        self.chat_mode = ChatMode.NONE
        self.chat_buffer = ""
        if not text:
            return
        self._tutorial_event("chat")
        if mode is ChatMode.COMPOSE_GLOBAL:
            self._submit_global_or_command(text)
        elif mode is ChatMode.COMPOSE_MAP:
            self.send_intent(Intent(kind="chat", data={"scope": "map", "text": text}))
        elif mode is ChatMode.COMPOSE_SQUAD:
            self.send_intent(Intent(kind="chat", data={"scope": "squad", "text": text}))

    def _submit_global_or_command(self, text: str) -> None:
        """The global chat box doubles as where /pm and /r commands are
        typed (not a separate compose mode) -- README §6 chat design."""
        lowered = text.lower()
        if lowered == "/pm" or lowered.startswith("/pm "):
            target, _, body = text[len("/pm") :].strip().partition(" ")
            body = body.strip()
            if not target or not body:
                self._speak("Format: /pm player message")
                return
            self.send_intent(
                Intent(kind="chat", data={"scope": "private", "target": target, "text": body})
            )
            return
        if lowered == "/r" or lowered.startswith("/r "):
            body = text[len("/r") :].strip()
            if not self.last_pm_sender:
                self._speak("No one to reply to.")
                return
            if not body:
                self._speak("Format: /r message")
                return
            self.send_intent(
                Intent(
                    kind="chat",
                    data={"scope": "private", "target": self.last_pm_sender, "text": body},
                )
            )
            return
        if lowered == "/sq" or lowered.startswith("/sq "):
            self._submit_squad_command(text[len("/sq") :].strip())
            return
        if lowered.startswith("/st ") or lowered == "/st":
            self._submit_staff_command(text[len("/st") :].strip())
            return
        self.send_intent(
            Intent(
                kind="chat", data={"scope": "global", "channel": self.chat_channel, "text": text}
            )
        )

    def _submit_staff_command(self, rest: str) -> None:
        """Staff tooling typed in the global box, /st <action> [args] --
        one dispatcher instead of a command per key. The server holds
        every permission; a non-staff player just hears "You don't have
        that power.", so the client doesn't need to know who's staff."""
        parts = rest.split()
        command = parts[0].lower() if parts else ""
        if command in ("kick", "warn", "mute", "freeze", "unfreeze", "goto", "bring", "report"):
            if len(parts) < 2:
                self._speak(
                    f"Format: /st {command} player"
                    + (" reason" if command in ("kick", "warn", "report") else "")
                )
                return
            data = {
                "action": {"goto": "teleport", "unfreeze": "freeze"}.get(command, command),
                "target": parts[1],
            }
            if command in ("kick", "warn", "report"):
                data["reason"] = rest.split(None, 2)[2] if len(parts) > 2 else ""
            if command == "mute" and len(parts) > 2 and parts[2].isdigit():
                data["minutes"] = int(parts[2])
            if command == "freeze":
                data["freeze"] = command != "unfreeze"
            if command == "report":
                data["reason"] = rest.split(None, 2)[2] if len(parts) > 2 else ""
            self.send_intent(Intent(kind="staff", data=data))
        elif command == "tempban":
            if len(parts) < 3:
                self._speak("Format: /st tempban player hours reason")
                return
            self.send_intent(
                Intent(
                    kind="staff",
                    data={
                        "action": "ban",
                        "target": parts[1],
                        "hours": int(parts[2]) if parts[2].isdigit() else parts[2],
                        "reason": rest.split(None, 3)[3] if len(parts) > 3 else "",
                    },
                )
            )
        elif command == "ban":
            if len(parts) < 2:
                self._speak("Format: /st ban player reason")
                return
            self.send_intent(
                Intent(
                    kind="staff",
                    data={
                        "action": "ban",
                        "target": parts[1],
                        "reason": rest.split(None, 2)[2] if len(parts) > 2 else "",
                        "confirm": rest.lower().endswith(" confirm"),
                    },
                )
            )
        elif command == "invisible":
            self.send_intent(Intent(kind="staff", data={"action": "invisible"}))
        elif command == "spectate" and parts[1:]:
            self.send_intent(Intent(kind="staff", data={"action": "spectate", "target": parts[1]}))
        elif command == "spectate":
            self.send_intent(Intent(kind="staff", data={"action": "spectate", "stop": True}))
        elif command == "staffchat" and rest[len(command) :].strip():
            self.send_intent(
                Intent(
                    kind="chat",
                    data={"scope": "staff", "text": rest[len("staffchat") :].strip()},
                )
            )
        elif command == "setrole" and len(parts) > 2:
            self.send_intent(
                Intent(
                    kind="staff",
                    data={"action": "setrole", "target": parts[1], "role": parts[2]},
                )
            )
        elif command == "setoverride" and len(parts) > 2:
            # /st setoverride player permission [grant|revoke|clear]
            mode = parts[3].lower() if len(parts) > 3 else "grant"
            granted = {"grant": True, "revoke": False}.get(mode)
            self.send_intent(
                Intent(
                    kind="staff",
                    data={
                        "action": "setoverride",
                        "target": parts[1],
                        "permission": parts[2],
                        "granted": granted,
                    },
                )
            )
        elif command == "serverupdate":
            data = {"action": "serverupdate"}
            if rest.lower().endswith(" confirm"):
                data["confirm"] = True
            self.send_intent(Intent(kind="staff", data=data))
        elif command == "reports":
            self.send_intent(Intent(kind="staff", data={"action": "reports"}))
        elif command == "appeals":
            self.send_intent(Intent(kind="staff", data={"action": "appeals"}))
        elif command == "approve" and len(parts) > 1:
            self.send_intent(
                Intent(
                    kind="staff",
                    data={"action": "decide_appeal", "id": parts[1], "approve": True},
                )
            )
        elif command == "deny" and len(parts) > 1:
            self.send_intent(
                Intent(
                    kind="staff",
                    data={"action": "decide_appeal", "id": parts[1], "approve": False},
                )
            )
        else:
            self._speak(
                "Staff commands: /st kick player reason, /st warn player reason, "
                "/st mute player minutes, /st freeze or unfreeze player, "
                "/st ban player reason confirm, /st tempban player hours reason, "
                "/st goto or bring player, /st invisible, /st spectate player, "
                "/st staffchat text, /st report player reason, /st reports, "
                "/st appeals, /st approve or deny appeal-id, "
                "/st setrole player role, /st setoverride player permission grant, revoke or clear, "
                "/st serverupdate confirm."
            )

    def _submit_squad_command(self, rest: str) -> None:
        """The /sq commands typed in the global box drive squad
        management -- same pattern as /pm and /r, so no pile of new
        modal screens. Accept/decline are the exception: they're keys
        (Y/N), because an invite you accept should be one press."""
        parts = rest.split(None, 1)
        command = parts[0].lower() if parts else ""
        argument = parts[1].strip() if len(parts) > 1 else ""
        if command == "create" and argument:
            self.send_intent(Intent(kind="squad", data={"action": "create", "name": argument}))
        elif command == "invite" and argument:
            self.send_intent(Intent(kind="squad", data={"action": "invite", "target": argument}))
        elif command == "kick" and argument:
            self.send_intent(Intent(kind="squad", data={"action": "kick", "target": argument}))
        elif command == "leave":
            self.send_intent(Intent(kind="squad", data={"action": "leave"}))
        elif command == "disband":
            self.send_intent(Intent(kind="squad", data={"action": "disband"}))
        else:
            self._speak(
                "Squad commands: /sq create name, /sq invite player, /sq leave, "
                "/sq kick player, /sq disband. Y accepts an invite, N declines."
            )

    def _start_channel_select(self) -> None:
        self.chat_mode = ChatMode.CHANNEL_SELECT
        if self.chat_channel in self._channel_codes:
            self._channel_select_index = self._channel_codes.index(self.chat_channel)
        else:
            self._channel_select_index = 0
        self._speak(
            "Select language channel. "
            f"{LANGUAGE_CHANNELS[self._channel_codes[self._channel_select_index]]}. "
            "Up and down arrows to browse, Enter to confirm, Escape to cancel."
        )

    def _handle_channel_select_key(self, pg_key: int) -> None:
        if pg_key == pygame.K_ESCAPE:
            self.chat_mode = ChatMode.NONE
            self._speak("Cancelled.")
        elif pg_key == pygame.K_RETURN:
            self.chat_channel = self._channel_codes[self._channel_select_index]
            self.chat_mode = ChatMode.NONE
            self._speak(f"Channel set to {LANGUAGE_CHANNELS[self.chat_channel]}.")
        elif pg_key == pygame.K_UP:
            self._channel_select_index = (self._channel_select_index - 1) % len(self._channel_codes)
            self._speak(LANGUAGE_CHANNELS[self._channel_codes[self._channel_select_index]])
        elif pg_key == pygame.K_DOWN:
            self._channel_select_index = (self._channel_select_index + 1) % len(self._channel_codes)
            self._speak(LANGUAGE_CHANNELS[self._channel_codes[self._channel_select_index]])

    def _sorted_weapon_ids(self) -> list[str]:
        return [
            w.weapon_id
            for w in sorted(
                self.weapon_registry.values(),
                key=lambda w: w.display_name or w.weapon_id,
            )
        ]

    def _weapon_label(self, weapon_id: str) -> str:
        config = self.weapon_registry.get(weapon_id)
        return (config.display_name or weapon_id) if config is not None else weapon_id

    def _handle_throw_key(self) -> None:
        """G only does anything for an explosive weapon (grenades, RPG --
        anything spawned as a projectile, per behavior.py). Sending the
        server a "throw" intent for a non-explosive weapon isn't a no-op
        there: it falls back to that weapon's own fire stats and spawns
        a projectile anyway (combat/projectile.py's stats-fallback,
        meant for a melee weapon's *thrown* alt-mode), so alongside a
        normal Control fire it read as "one keypress, two shots" (bug
        reported live 2026-08-23)."""
        config = self.weapon_registry.get(self.current_weapon_id)
        if config is not None and behavior_for(config) is WeaponBehavior.EXPLOSIVE:
            self.send_intent(Intent(kind="throw"))

    def _handle_enter_vehicle_key(self) -> None:
        """B boards the nearest known vehicle if unseated, or exits the
        one you're in -- context-sensitive on self.own.seat, same "one
        key, two meanings" pattern as every other contextual action here.
        The server is authoritative on range (VEHICLE_ENTER_RANGE); this
        just picks a plausible target from what we already know about."""
        if self.own.vehicle_id is not None:
            self.send_intent(Intent(kind="exit_vehicle"))
            return
        if not self.vehicles:
            self._speak("No vehicle nearby.")
            return
        nearest = min(
            self.vehicles.values(),
            key=lambda v: math.dist((self.own.x, self.own.y), (v["x"], v["y"])),
        )
        self.send_intent(Intent(kind="enter_vehicle", data={"vehicle_id": nearest["id"]}))

    def _handle_switch_seat_key(self) -> None:
        """N (dev-only, IS_DEV_BUILD) cycles to the next empty seat in the
        vehicle you're already in -- e.g. driver -> gunner -- without a
        full exit/re-enter. No-op if not seated; the server decides
        whether another seat is actually free."""
        if self.own.vehicle_id is None:
            return
        self.send_intent(Intent(kind="switch_seat"))

    def _start_weapon_select(self) -> None:
        weapon_ids = self._sorted_weapon_ids()
        if not weapon_ids:
            self._speak("No weapons available.")
            return
        self.chat_mode = ChatMode.WEAPON_SELECT
        self._weapon_select_index = (
            weapon_ids.index(self.current_weapon_id) if self.current_weapon_id in weapon_ids else 0
        )
        self._speak(
            "Select weapon. "
            f"{self._weapon_label(weapon_ids[self._weapon_select_index])}. "
            "Up and down arrows to browse, Enter to equip, Escape to cancel."
        )

    def _handle_weapon_select_key(self, pg_key: int) -> None:
        weapon_ids = self._sorted_weapon_ids()
        if pg_key == pygame.K_ESCAPE:
            self.chat_mode = ChatMode.NONE
            self._speak("Cancelled.")
        elif pg_key == pygame.K_RETURN:
            self.current_weapon_id = weapon_ids[self._weapon_select_index]
            self.chat_mode = ChatMode.NONE
            self.send_intent(
                Intent(kind="switch_weapon", data={"weapon_id": self.current_weapon_id})
            )
            self._speak(f"Equipped {self._weapon_label(self.current_weapon_id)}.")
        elif pg_key == pygame.K_UP:
            self._weapon_select_index = (self._weapon_select_index - 1) % len(weapon_ids)
            self._speak(self._weapon_label(weapon_ids[self._weapon_select_index]))
        elif pg_key == pygame.K_DOWN:
            self._weapon_select_index = (self._weapon_select_index + 1) % len(weapon_ids)
            self._speak(self._weapon_label(weapon_ids[self._weapon_select_index]))

    def _sorted_loadout_ids(self) -> list[str]:
        return sorted(self.loadouts, key=lambda p: (self.loadouts[p].display_name.lower(), p))

    def _start_loadout_select(self) -> None:
        preset_ids = self._sorted_loadout_ids()
        if not preset_ids:
            self._speak("No loadouts available.")
            return
        self.chat_mode = ChatMode.LOADOUT_SELECT
        self._loadout_select_index = preset_ids.index("default") if "default" in preset_ids else 0
        self._speak(
            "Select loadout. "
            f"{self._loadout_label(preset_ids[self._loadout_select_index])}. "
            "Up and down arrows to browse, Enter to apply, Escape to cancel."
        )

    def _loadout_label(self, preset_id: str) -> str:
        loadout = self.loadouts.get(preset_id)
        return loadout.display_name if loadout is not None else preset_id

    def _handle_loadout_select_key(self, pg_key: int) -> None:
        preset_ids = self._sorted_loadout_ids()
        if pg_key == pygame.K_ESCAPE:
            self.chat_mode = ChatMode.NONE
            self._speak("Cancelled.")
        elif pg_key == pygame.K_RETURN:
            preset_id = preset_ids[self._loadout_select_index]
            self.chat_mode = ChatMode.NONE
            self.send_intent(Intent(kind="loadout", data={"name": preset_id}))
            # The server confirms with the equipped weapon; this echo
            # just makes the menu feel immediate.
            self._speak(f"Applying {self._loadout_label(preset_id)}.")
        elif pg_key == pygame.K_UP:
            self._loadout_select_index = (self._loadout_select_index - 1) % len(preset_ids)
            self._speak(self._loadout_label(preset_ids[self._loadout_select_index]))
        elif pg_key == pygame.K_DOWN:
            self._loadout_select_index = (self._loadout_select_index + 1) % len(preset_ids)
            self._speak(self._loadout_label(preset_ids[self._loadout_select_index]))

    # -- skill menu (Phase 4.4) -----------------------------------------

    def _open_skill_menu(self) -> None:
        # Open immediately (input captured during the round trip); the
        # server's snapshot announce speaks the prompt, or a skill_error
        # closes the menu with the reason.
        self.chat_mode = ChatMode.SKILL_SELECT
        self.send_intent(Intent(kind="skill", data={"action": "list"}))

    def _skill_entries(self) -> list[dict]:
        if not self.skill_state:
            return []
        return self.skill_state.get("skills", [])

    def _speak_skill_row(self, prompt: bool = False) -> None:
        entries = self._skill_entries()
        if not entries:
            self._speak("No skills available.")
            return
        entry = entries[self._skill_select_index % len(entries)]
        parts = []
        if prompt:
            points = self.skill_state.get("points", 0)
            parts.append("Skill tree. Arrows to browse, Enter to buy or activate, Escape to close.")
        parts.append(f"{entry['name']}, level {entry['level']} of {entry['max_level']}.")
        parts.append(entry["description"])
        if entry["next_cost"] is not None:
            points = self.skill_state.get("points", 0)
            parts.append(f"Next level costs {entry['next_cost']}. You have {points} skill points.")
        else:
            parts.append("Fully mastered.")
        if not entry["unlocked"]:
            parts.append(f"Unlocks at rank {entry['unlock_rank']}.")
        if entry["active"] and entry["cooldown_left_ms"] > 0:
            parts.append(f"Ready in {entry['cooldown_left_ms'] / 1000:.0f} seconds.")
        self._speak(" ".join(str(p) for p in parts))

    def _handle_skill_select_key(self, pg_key: int) -> None:
        entries = self._skill_entries()
        if pg_key == pygame.K_ESCAPE:
            self.chat_mode = ChatMode.NONE
            self._speak("Cancelled.")
        elif not entries:
            self.chat_mode = ChatMode.NONE
            self._speak("No skills available.")
        elif pg_key == pygame.K_UP:
            self._skill_select_index = (self._skill_select_index - 1) % len(entries)
            self._speak_skill_row()
        elif pg_key == pygame.K_DOWN:
            self._skill_select_index = (self._skill_select_index + 1) % len(entries)
            self._speak_skill_row()
        elif pg_key == pygame.K_RETURN:
            entry = entries[self._skill_select_index % len(entries)]
            # Context-dependent Enter: an owned active skill activates,
            # everything else buys the next level. The server's answer
            # (skill / skill_error announce) says what happened.
            if entry["active"] and entry["owned"]:
                self.send_intent(Intent(kind="skill", data={"action": "use", "name": entry["id"]}))
            else:
                self.send_intent(Intent(kind="skill", data={"action": "buy", "name": entry["id"]}))

    # -- attachment menu (Phase 4.5) --------------------------------------

    def _open_attachment_menu(self) -> None:
        # Like the skill menu: open now, the snapshot announce fills it
        # (or attachment_error closes it with the reason).
        self.chat_mode = ChatMode.ATTACHMENT_SELECT
        self.send_intent(Intent(kind="attachment", data={"action": "list"}))

    def _attachment_entries(self) -> list[dict]:
        if not self.attachment_state:
            return []
        return self.attachment_state.get("attachments", [])

    def _speak_attachment_row(self) -> None:
        entries = self._attachment_entries()
        if not entries:
            self._speak("No attachments available.")
            return
        entry = entries[self._attachment_select_index % len(entries)]
        if entry["owned"]:
            self._speak(f"{entry['name']}, already attached.")
        elif not entry["fits"]:
            self._speak(f"{entry['name']}, doesn't fit this weapon.")
        else:
            points = self.attachment_state.get("points", 0)
            self._speak(f"{entry['name']}, costs {entry['cost']} points, you have {points}.")

    def _handle_attachment_select_key(self, pg_key: int) -> None:
        entries = self._attachment_entries()
        if pg_key == pygame.K_ESCAPE:
            self.chat_mode = ChatMode.NONE
            self._speak("Cancelled.")
        elif not entries:
            self.chat_mode = ChatMode.NONE
            self._speak("No attachments available.")
        elif pg_key == pygame.K_UP:
            self._attachment_select_index = (self._attachment_select_index - 1) % len(entries)
            self._speak_attachment_row()
        elif pg_key == pygame.K_DOWN:
            self._attachment_select_index = (self._attachment_select_index + 1) % len(entries)
            self._speak_attachment_row()
        elif pg_key == pygame.K_RETURN:
            entry = entries[self._attachment_select_index % len(entries)]
            if entry["owned"] or not entry["fits"]:
                self._speak("Already attached." if entry["owned"] else "Doesn't fit this weapon.")
                return
            self.send_intent(Intent(kind="attachment", data={"action": "buy", "name": entry["id"]}))

    # -- chat settings menu (Phase 4.6) -----------------------------------

    def _start_chat_settings(self) -> None:
        self.chat_mode = ChatMode.CHAT_SETTINGS
        self._chat_settings_index = 0
        self._speak("Chat settings. Arrows to choose a stream, Enter to toggle, Escape to close.")
        self._speak_chat_settings_row()

    def _speak_chat_settings_row(self) -> None:
        stream, label = CHAT_CHANNELS[self._chat_settings_index]
        state = "audible" if self.chat_verbosity.hears(stream) else "muted"
        self._speak(f"{label}: {state}.")

    def _handle_chat_settings_key(self, pg_key: int) -> None:
        if pg_key == pygame.K_ESCAPE:
            self.chat_mode = ChatMode.NONE
            self._speak("Chat settings closed.")
        elif pg_key == pygame.K_UP:
            self._chat_settings_index = (self._chat_settings_index - 1) % len(CHAT_CHANNELS)
            self._speak_chat_settings_row()
        elif pg_key == pygame.K_DOWN:
            self._chat_settings_index = (self._chat_settings_index + 1) % len(CHAT_CHANNELS)
            self._speak_chat_settings_row()
        elif pg_key in (pygame.K_RETURN, pygame.K_SPACE):
            stream, label = CHAT_CHANNELS[self._chat_settings_index]
            audible = self.chat_verbosity.toggle(stream)
            state = "audible" if audible else "muted"
            self._speak(f"{label}: {state}.")
            if self._chat_settings_path is not None:
                self.chat_verbosity.save(self._chat_settings_path)

    # -- main loop ------------------------------------------------------

    def run(self) -> Announce | None:
        from iron_front.client.audio.pack_file_system import open_server_from_env
        from iron_front.client.dll_bootstrap import bootstrap

        bootstrap()

        pygame.init()
        pygame.display.set_mode(WINDOW_SIZE)
        pygame.display.set_caption("Iron Front")
        pygame.event.pump()
        _focus_game_window()

        # Optional visual HUD (Phase 8): a second window for sighted
        # players. Off by default -- this is an audio-first game.
        self.visual_hud = None
        if visual_hud_enabled():
            try:
                from iron_front.client.ui.visual_hud import VisualHud

                self.visual_hud = VisualHud(self.map_data.maxx, self.map_data.maxy)
            except Exception:
                log.exception("visual HUD unavailable; continuing without it")

        from iron_front.client.config import ClientConfig, resolve_output_device_driver_id

        client_cfg = ClientConfig.load()
        driver_id = resolve_output_device_driver_id(client_cfg)

        self.engine = AudioEngine()
        self.engine.init(driver_id=driver_id)
        self.pool = SoundPool(self.engine)

        # The sealed library (Phase 2.7), when configured -- file I/O is
        # rerouted so `ifp://<entry>` paths decrypt straight out of the
        # archive; everything else falls through to disk unchanged.
        # self.sound_pack is set alongside so every mapped filename is
        # *addressed* as a pack URI too (see _sound_path) -- addressing
        # and serving flip together or not at all.
        pack_server = open_server_from_env()
        if pack_server is not None:
            self.sound_pack = pack_server.pack
            pack_server.attach(self.engine.system)
            log.info(
                "playing sounds from archive %s (%d entries)",
                pack_server.pack.path,
                len(pack_server.pack),
            )

        self.start_networking()
        self._running = True
        clock = pygame.time.Clock()
        last_move_send = 0.0

        try:
            while self._running:
                for pg_event in pygame.event.get():
                    if pg_event.type == pygame.QUIT:
                        self._running = False
                    elif pg_event.type == pygame.KEYDOWN:
                        self.handle_keydown(pg_event.key)
                    elif pg_event.type == pygame.TEXTINPUT:
                        self.handle_text_input(pg_event.text)

                self._drain_incoming()

                now = time.monotonic()
                if now - last_move_send >= 1 / MOVE_SEND_HZ:
                    self.poll_and_send_movement(pygame.key.get_pressed())
                    last_move_send = now

                self.engine.set_listener_position(
                    self.own.x,
                    self.own.y,
                    self.own.z,
                    facing_deg=self.own.facing,
                    velocity=self._own_velocity,
                )
                self.engine.update()
                sync_ambience(
                    self.pool,
                    self.map_data,
                    self.own.x,
                    self.own.y,
                    self.own.z,
                    self.sounds_dir,
                    path_for=self._sound_path,
                )
                # sync_entity_sounds keys pooled channels by "entity:<id>"
                # -- fine today since it has no other caller, but if a
                # future feature also uses it for player entities, vehicle
                # instance ids (VehicleSim._next_id) and entity ids
                # (World._next_id) are separate sequences that can collide.
                sync_entity_sounds(self.pool, list(self.vehicles.values()), self._sound_for_vehicle)
                for vehicle_id, vehicle in self.vehicles.items():
                    if vehicle.get("destroyed"):
                        continue
                    self.pool.set_channel_params(
                        f"{ENTITY_KEY_PREFIX}{vehicle_id}",
                        volume=ENGINE_VOLUME,
                        pitch=self._vehicle_pitch.get(vehicle_id, ENGINE_PITCH_IDLE),
                        velocity=self._vehicle_velocity.get(vehicle_id),
                    )

                if self.visual_hud is not None:
                    try:
                        self.visual_hud.draw(
                            {
                                "id": self.entity_id,
                                "x": self.own.x,
                                "y": self.own.y,
                                "facing": self.own.facing,
                                "hp": self.own.hp,
                            },
                            self.entities,
                            self.vehicles,
                        )
                    except Exception:
                        log.exception("visual HUD draw failed; disabling it")
                        self.visual_hud = None

                clock.tick(FRAME_RATE)
        finally:
            self._cleanup()
        return self.map_catalog

    def _drain_incoming(self) -> None:
        while True:
            try:
                message = self.incoming.get_nowait()
            except queue.Empty:
                return
            if message is None:
                self._running = False
                return
            self.process_message(message)

    def _cleanup(self) -> None:
        if self.pool is not None:
            for key in list(self.pool.active_keys):
                self.pool.stop(key)
        if self.engine is not None:
            self.engine.close()
        pygame.quit()

        if self.map_catalog is not None:
            return

        writer = self.writer

        async def _close() -> None:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass  # connection may already be gone (server-initiated disconnect)

        self.network.submit(_close())


def run_game_session(
    network: Any,
    reader: Any,
    writer: Any,
    channel: SecureChannel,
    entity_id: int,
    start_x: float,
    start_y: float,
    start_z: float,
    map_id: str,
    speech: SpeechEngine | None,
    keymap: KeyMap | None = None,
) -> Announce | None:
    content = ContentRegistry.load(DEFAULT_CONTENT_DIR)
    map_data = content.map(map_id)
    session = GameSession(
        network=network,
        reader=reader,
        writer=writer,
        channel=channel,
        entity_id=entity_id,
        start_x=start_x,
        start_y=start_y,
        start_z=start_z,
        keymap=keymap or KeyMap(),
        speech=speech,
        map_data=map_data,
        weapon_registry=content.weapons,
        vehicle_registry=content.vehicles,
        loadouts=content.loadouts,
        language_table=preferences.load_language_table(),
    )
    session._chat_settings_path = preferences.chat_settings_path()
    session.chat_verbosity = ChatVerbosity.load(session._chat_settings_path)
    session._keymap_path = preferences.keymap_path()
    session._tutorial_path = preferences.tutorial_path()
    session._audio_settings_path = preferences.audio_settings_path()
    session.audio_verbosity = AudioVerbosity.load(session._audio_settings_path)
    session._apply_audio_verbosity()
    session.tutorial = TutorialCoach.load(session._tutorial_path)
    if session.tutorial.active:
        first = session.tutorial.current_instruction()
        if first is not None:
            session._speak(first, Priority.NORMAL)
    return session.run()
