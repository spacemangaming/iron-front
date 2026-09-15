"""wx weapon editor (Phase 6.5, README §8b) -- a face on the tested
core in `common/data_editor.py`, talking to the server over the same
authenticated protocol the game uses (the donor's editor was a menu
tree over its network protocol; this is the same idea with native wx
controls, so it stays screen-reader friendly for free).

Connection model: the editor opens its OWN login (an owner account --
`content_publish` ships on the Owner role) and does one
request/response announce per operation, instead of riding the game
session's firehose. Stats publish to the server (audited); the fire-
sound picker edits the LOCAL sound map (`content/sounds/weapons.json`)
because sounds are client-side presentation.

Linux/dev note: like the rest of client/ui, this module imports wx
guardedly; without wx nothing here is constructible, but the module
still imports (the core it drives is fully testable without it).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from iron_front.common.data_editor import (
    archive_index,
    sound_candidates,
    test_fire_report,
    validate_draft,
)

log = logging.getLogger(__name__)

try:
    import wx

    WX_AVAILABLE = True
except ImportError:
    wx = None  # type: ignore[assignment]
    WX_AVAILABLE = False

if WX_AVAILABLE:

    from iron_front.client.speech.tts import Priority, SpeechEngine
    from iron_front.client.ui.shell import authenticate
    from iron_front.common.protocol import Announce, Intent
    from iron_front.common.soundmap import DEFAULT_WEAPONS_PATH

    class _EditorFrameBase(wx.Frame):
        """Connection row, status line, sound picker, and the one-
        request/one-announce machinery; the weapon/vehicle subclasses
        supply the form and the publish actions."""

        frame_title = "Iron Front Data Editor"

        def __init__(
            self,
            network: Any,
            speech: SpeechEngine | None,
            host: str = "127.0.0.1",
            port: int = 8765,
        ) -> None:
            super().__init__(None, title=self.frame_title)
            self.network = network
            self.speech = speech
            self.host = host
            self.port = port
            self.reader = None
            self.writer = None
            self.channel = None
            self.weapon_id = ""
            self.fire_sounds: list[str] = []
            self._sound_index: list[str] = []
            self._pending: bool = False

            panel = wx.Panel(self)
            sizer = wx.BoxSizer(wx.VERTICAL)

            connect_row = wx.BoxSizer(wx.HORIZONTAL)
            self.host_ctrl = wx.TextCtrl(panel, value=host)
            self.port_ctrl = wx.TextCtrl(panel, value=str(port))
            self.user_ctrl = wx.TextCtrl(panel)
            self.pass_ctrl = wx.TextCtrl(panel, style=wx.TE_PASSWORD)
            self.connect_button = wx.Button(panel, label="&Connect")
            for label, ctrl in (
                ("&Host", self.host_ctrl),
                ("P&ort", self.port_ctrl),
                ("&User", self.user_ctrl),
                ("&Password", self.pass_ctrl),
            ):
                connect_row.Add(wx.StaticText(panel, label=label), 0, wx.ALL, 3)
                connect_row.Add(ctrl, 1, wx.ALL, 3)
            connect_row.Add(self.connect_button, 0, wx.ALL, 3)
            sizer.Add(connect_row, 0, wx.EXPAND)

            self._build_form(panel, sizer)

            sizer.Add(wx.StaticText(panel, label="Sound picker (searches the live archive)"))
            search_row = wx.BoxSizer(wx.HORIZONTAL)
            self.search_ctrl = wx.TextCtrl(panel)
            self.search_button = wx.Button(panel, label="&Search sounds")
            search_row.Add(self.search_ctrl, 1, wx.ALL)
            search_row.Add(self.search_button, 0, wx.ALL)
            sizer.Add(search_row, 0, wx.EXPAND)
            self.results_list = wx.ListBox(panel, size=(-1, 120))
            self.add_sound_button = wx.Button(panel, label="&Add to fire sounds")
            self.fire_sounds_list = wx.ListBox(panel, size=(-1, 80))
            self.remove_sound_button = wx.Button(panel, label="&Remove sound")
            self.save_sounds_button = wx.Button(panel, label="Sa&ve fire sounds locally")
            sizer.Add(self.results_list, 0, wx.EXPAND)
            sizer.Add(self.add_sound_button, 0, wx.ALL)
            sizer.Add(self.fire_sounds_list, 0, wx.EXPAND)
            sizer.Add(self.remove_sound_button, 0, wx.ALL)
            sizer.Add(self.save_sounds_button, 0, wx.ALL)

            action_row = wx.BoxSizer(wx.HORIZONTAL)
            self.load_button = wx.Button(panel, label="&Load weapon from server")
            self.test_fire_button = wx.Button(panel, label="&Test fire")
            self.reload_check = wx.CheckBox(panel, label="Hot-re&load after publish")
            self.publish_button = wx.Button(panel, label="&Publish to server")
            for widget in (self.load_button, self.test_fire_button, self.reload_check, self.publish_button):
                action_row.Add(widget, 0, wx.ALL)
            sizer.Add(action_row, 0, wx.EXPAND)

            self.status_ctrl = wx.StaticText(panel, label="Not connected.")
            sizer.Add(self.status_ctrl, 0, wx.ALL)

            panel.SetSizer(sizer)
            self.Fit()

            self.connect_button.Bind(wx.EVT_BUTTON, lambda evt: self._connect())
            self.load_button.Bind(wx.EVT_BUTTON, lambda evt: self._load_current())
            self.publish_button.Bind(wx.EVT_BUTTON, lambda evt: self._publish_current())
            self.test_fire_button.Bind(wx.EVT_BUTTON, lambda evt: self._sandbox())
            self.search_button.Bind(wx.EVT_BUTTON, lambda evt: self._search_sounds())
            self.add_sound_button.Bind(wx.EVT_BUTTON, lambda evt: self._add_sound())
            self.remove_sound_button.Bind(wx.EVT_BUTTON, lambda evt: self._remove_sound())
            self.save_sounds_button.Bind(wx.EVT_BUTTON, lambda evt: self._save_sound_map())
            self.test_fire_button.Bind(wx.EVT_BUTTON, lambda evt: self._test_fire())

        # -- narration -------------------------------------------------

        def _speak(self, text: str) -> None:
            self._set_status(text)
            if self.speech is not None:
                self.speech.output(text, priority=Priority.NORMAL)

        def _set_status(self, text: str) -> None:
            self.status_ctrl.SetLabel(text)

        # -- connection (own login, one request/response per op) --------

        def _connect(self) -> None:
            future = self.network.submit(
                authenticate(
                    self.host_ctrl.GetValue().strip(),
                    int(self.port_ctrl.GetValue() or "8765"),
                    "login",
                    self.user_ctrl.GetValue().strip(),
                    self.pass_ctrl.GetValue(),
                )
            )
            future.add_done_callback(lambda f: wx.CallAfter(self._on_connected, f))

        def _on_connected(self, future) -> None:
            try:
                reader, writer, channel, response = future.result()
            except OSError as exc:
                self._speak(f"Connection failed: {exc}")
                return
            if not (isinstance(response, Announce) and response.kind == "welcome"):
                text = response.text if isinstance(response, Announce) else "Login refused."
                self._speak(f"Login failed: {text}")
                return
            self.reader, self.writer, self.channel = reader, writer, channel
            self._speak("Connected to server as editor.")

        def _request(self, data: dict) -> None:
            """One data_edit intent, one data_edit_result announce back --
            the editor's connection carries nothing else."""
            if self._pending or self.channel is None:
                if self.channel is None:
                    self._speak("Connect first.")
                return
            self._pending = True
            reader, writer, channel = self.reader, self.writer, self.channel

            from iron_front.common.protocol import read_secure_message, send_secure_message

            async def exchange() -> Announce:
                await send_secure_message(writer, Intent(kind="data_edit", data=data), channel)
                response = await read_secure_message(reader, channel)
                return response

            future = self.network.submit(exchange())
            future.add_done_callback(lambda f: wx.CallAfter(self._on_result, f))

        def _fill_fields(self, item_id: str, doc: dict) -> None:
            """Polymorphic: each editor maps a served doc onto its form."""
            raise NotImplementedError

        def _on_result(self, future) -> None:
            self._pending = False
            try:
                response = future.result()
            except OSError as exc:
                self._speak(f"Editor request failed: {exc}")
                return
            if not (isinstance(response, Announce) and response.kind == "data_edit_result"):
                self._speak("Unexpected server response.")
                return
            data = response.data or {}
            if not data.get("ok"):
                self._speak(". ".join(str(e) for e in data.get("errors", ["refused"])))
                return
            if "doc" in data:
                item_id = data.get("weapon_id") or data.get("vehicle_id") or ""
                self._fill_fields(item_id, data["doc"])
                self._speak(f"Loaded {item_id}.")
            else:
                item_id = data.get("weapon_id") or data.get("vehicle_id") or ""
                self._speak(
                    f"Published {item_id}"
                    + (", hot reloaded." if data.get("reloaded") else ".")
                )

        # -- subclass hooks ---------------------------------------------

        def _build_form(self, panel, sizer) -> None:
            raise NotImplementedError

        def _load_current(self) -> None:
            raise NotImplementedError

        def _publish_current(self) -> None:
            raise NotImplementedError

        def _sandbox(self) -> None:
            raise NotImplementedError

        # -- sound picker (local archive index -> local sound map) ------

        def _build_sound_index(self) -> list[str]:
            from iron_front.client.audio.pack_file_system import open_server_from_env
            from iron_front.client.game.session import SOUNDS_DIR

            pack_server = open_server_from_env()
            if pack_server is not None:
                return archive_index(sorted(pack_server.pack.names()), None)
            return archive_index(None, SOUNDS_DIR)

        def _search_sounds(self) -> None:
            if not self._sound_index:
                self._sound_index = self._build_sound_index()
            query = self.search_ctrl.GetValue()
            found = sound_candidates(query, self._sound_index)
            self.results_list.Set(found)
            self._speak(f"{len(found)} sounds match {query}." if found else "No sounds match.")

        def _add_sound(self) -> None:
            selected = self.results_list.GetStringSelection()
            if selected and selected not in self.fire_sounds:
                self.fire_sounds.append(selected)
                self.fire_sounds_list.Set(self.fire_sounds)
                self._speak(f"Added {selected}.")

        def _remove_sound(self) -> None:
            selected = self.fire_sounds_list.GetStringSelection()
            if selected in self.fire_sounds:
                self.fire_sounds.remove(selected)
                self.fire_sounds_list.Set(self.fire_sounds)
                self._speak(f"Removed {selected}.")

        def _save_sound_map(self) -> None:
            """Write the fire-sound list into the LOCAL sound map
            (content/sounds/weapons.json) -- client-side presentation,
            never shipped through the server."""
            if not self.weapon_id:
                self._speak("Load or name a weapon first.")
                return
            path = Path(DEFAULT_WEAPONS_PATH)
            try:
                mapping = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            except (OSError, json.JSONDecodeError):
                mapping = {}
            entry = mapping.get(self.weapon_id, {})
            entry["fire"] = self.fire_sounds
            mapping[self.weapon_id] = entry
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(mapping, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            self._speak(f"Saved {len(self.fire_sounds)} fire sounds for {self.weapon_id} locally.")


    class WeaponEditorFrame(_EditorFrameBase):
        """6.5: the weapon stat form, publish (audited, hot-reload
        optional), and the spoken sandbox test-fire."""

        frame_title = "Iron Front Weapon Editor"

        def _build_form(self, panel, sizer) -> None:
            form = wx.FlexGridSizer(cols=2, vgap=3, hgap=6)
            self.fields: dict[str, wx.Control] = {}
            text_fields = (
                ("Weapon &id", "weapon_id", ""),
                ("Display &name", "display_name", ""),
                ("&Category", "category", "secondary"),
                ("&Behavior", "behavior", "hitscan"),
                ("Fire &interval (ms)", "fire_interval", "250"),
                ("&Range", "range", "30"),
                ("&Min damage", "min_damage", "14"),
                ("M&ax damage", "max_damage", "22"),
                ("&Spread", "spread", "3"),
                ("&Mag size (empty = infinite)", "mag_size", "15"),
                ("R&eload time (ms)", "reload_time", "1800"),
                ("Amm&o type", "ammo_type", ""),
            )
            for label, key, value in text_fields:
                label_ctrl = wx.StaticText(panel, label=label)
                entry = wx.TextCtrl(panel, value=value)
                self.fields[key] = entry
                form.Add(label_ctrl, 0, wx.ALL)
                form.Add(entry, 1, wx.ALL | wx.EXPAND)
            self.auto_check = wx.CheckBox(panel, label="&Full auto")
            self.bullet_check = wx.CheckBox(panel, label="&Bullet (hitscan projectile)")
            self.bullet_check.SetValue(True)
            form.Add(self.auto_check, 0, wx.ALL)
            form.Add(self.bullet_check, 0, wx.ALL)
            sizer.Add(form, 0, wx.EXPAND)

        def _doc(self) -> dict:
            def number(key: str) -> object:
                raw = self.fields[key].GetValue().strip()
                if not raw:
                    return None
                return float(raw) if "." in raw else int(raw)

            doc: dict = {
                "bullet": self.bullet_check.GetValue(),
                "auto": self.auto_check.GetValue(),
                "fire_interval": number("fire_interval"),
                "range": number("range"),
                "min_damage": number("min_damage"),
                "max_damage": number("max_damage"),
                "spread": number("spread"),
            }
            for key in ("display_name", "category", "behavior", "ammo_type"):
                value = self.fields[key].GetValue().strip()
                if value:
                    doc[key] = value
            for key in ("mag_size", "reload_time"):
                value = number(key)
                if value is not None:
                    doc[key] = value
            return doc

        def _fill_fields(self, item_id: str, doc: dict) -> None:
            self.weapon_id = item_id
            self.fields["weapon_id"].SetValue(item_id)
            for key, control in self.fields.items():
                if key == "weapon_id":
                    continue
                value = doc.get(key)
                control.SetValue("" if value is None else str(value))
            self.auto_check.SetValue(bool(doc.get("auto")))
            self.bullet_check.SetValue(bool(doc.get("bullet", True)))

        def _load_current(self) -> None:
            self._request(
                {"action": "get_weapon", "weapon_id": self.fields["weapon_id"].GetValue().strip()}
            )

        def _publish_current(self) -> None:
            weapon_id = self.fields["weapon_id"].GetValue().strip()
            doc = self._doc()
            problems = validate_draft(weapon_id, doc)
            if problems:
                self._speak(f"Not published. {problems[0]}")
                return
            self._request(
                {
                    "action": "publish_weapon",
                    "weapon_id": weapon_id,
                    "doc": doc,
                    "reload": self.reload_check.GetValue(),
                }
            )

        def _sandbox(self) -> None:
            self._speak(test_fire_report(self._doc()))

    class VehicleEditorFrame(_EditorFrameBase):
        """6.6: same pattern as the weapon editor, for vehicles -- seat
        layout and mounted-weapon assignment included, with the
        mounted-weapon id cross-checked against the server's live weapon
        roster at publish time."""

        frame_title = "Iron Front Vehicle Editor"

        def _build_form(self, panel, sizer) -> None:
            form = wx.FlexGridSizer(cols=2, vgap=3, hgap=6)
            self.fields: dict[str, wx.Control] = {}
            text_fields = (
                ("Vehicle &id", "vehicle_id", ""),
                ("Display &name", "display_name", ""),
                ("&Seats (comma separated)", "seats", "driver"),
                ("Mounted &weapon id (empty = none)", "mounted_weapon_id", ""),
                ("Wea&pon seat", "weapon_seat", ""),
                ("&Speed", "speed", "18"),
                ("&Turn rate", "turn_rate", "30"),
                ("&Armor (hp)", "hp", "60"),
            )
            for label, key, value in text_fields:
                label_ctrl = wx.StaticText(panel, label=label)
                entry = wx.TextCtrl(panel, value=value)
                self.fields[key] = entry
                form.Add(label_ctrl, 0, wx.ALL)
                form.Add(entry, 1, wx.ALL | wx.EXPAND)
            self.turreted_check = wx.CheckBox(panel, label="&Turreted")
            self.fixed_wing_check = wx.CheckBox(panel, label="Fi&xed wing")
            self.terrain_choice = wx.Choice(panel, choices=["ground", "water", "air"])
            self.terrain_choice.SetSelection(0)
            form.Add(wx.StaticText(panel, label="Te&rrain"), 0, wx.ALL)
            form.Add(self.terrain_choice, 0, wx.ALL)
            form.Add(self.turreted_check, 0, wx.ALL)
            form.Add(self.fixed_wing_check, 0, wx.ALL)
            for label, key, value in (
                ("Mi&n altitude", "min_altitude", ""),
                ("M&ax altitude", "max_altitude", ""),
                ("Cli&mb rate", "climb_rate", ""),
            ):
                label_ctrl = wx.StaticText(panel, label=label)
                entry = wx.TextCtrl(panel, value=value)
                self.fields[key] = entry
                form.Add(label_ctrl, 0, wx.ALL)
                form.Add(entry, 1, wx.ALL | wx.EXPAND)
            sizer.Add(form, 0, wx.EXPAND)

        def _doc(self) -> dict:
            def number(key: str) -> object:
                raw = self.fields[key].GetValue().strip()
                if not raw:
                    return None
                return float(raw) if "." in raw else int(raw)

            doc: dict = {
                "speed": number("speed"),
                "turn_rate": number("turn_rate"),
                "hp": number("hp"),
                "seats": [s.strip() for s in self.fields["seats"].GetValue().split(",") if s.strip()],
                "terrain": self.terrain_choice.GetStringSelection() or "ground",
                "turreted": self.turreted_check.GetValue(),
                "fixed_wing": self.fixed_wing_check.GetValue(),
            }
            name = self.fields["display_name"].GetValue().strip()
            if name:
                doc["display_name"] = name
            for key in ("mounted_weapon_id", "weapon_seat", "min_altitude", "max_altitude", "climb_rate"):
                value = (
                    self.fields[key].GetValue().strip()
                    if key in ("mounted_weapon_id", "weapon_seat")
                    else number(key)
                )
                if value not in (None, ""):
                    doc[key] = value
            return doc

        def _fill_fields(self, item_id: str, doc: dict) -> None:
            self.weapon_id = item_id
            self.fields["vehicle_id"].SetValue(item_id)
            for key, control in self.fields.items():
                if key == "vehicle_id":
                    continue
                value = doc.get(key)
                control.SetValue("" if value is None else str(value))
            self.fields["seats"].SetValue(", ".join(doc.get("seats") or []))
            self.turreted_check.SetValue(bool(doc.get("turreted")))
            self.fixed_wing_check.SetValue(bool(doc.get("fixed_wing")))
            terrain = doc.get("terrain") or "ground"
            index = self.terrain_choice.FindString(terrain)
            self.terrain_choice.SetSelection(max(index, 0))

        def _load_current(self) -> None:
            self._request(
                {"action": "get_vehicle", "vehicle_id": self.fields["vehicle_id"].GetValue().strip()}
            )

        def _publish_current(self) -> None:
            from iron_front.common.data_editor import validate_vehicle_draft

            vehicle_id = self.fields["vehicle_id"].GetValue().strip()
            doc = self._doc()
            problems = validate_vehicle_draft(vehicle_id, doc)
            if problems:
                self._speak(f"Not published. {problems[0]}")
                return
            self._request(
                {
                    "action": "publish_vehicle",
                    "vehicle_id": vehicle_id,
                    "doc": doc,
                    "reload": self.reload_check.GetValue(),
                }
            )

        def _sandbox(self) -> None:
            from iron_front.common.data_editor import test_drive_report

            self._speak(test_drive_report(self._doc()))
