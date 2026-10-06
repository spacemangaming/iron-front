"""wx client shell (Phase 1.9): a login screen wired to the real
register/login network flow and to prism speech for narration.

wx isn't installed at all on non-Windows dev boxes (see pyproject.toml's
`sys_platform == 'win32'` marker) -- unlike pyfmodex, which installs but
fails at DLL-load time, `import wx` raises ModuleNotFoundError outright
here. Guarded the same way as client/audio/engine.py so this module stays
safely importable everywhere; WxLoginFrame is only defined when wx is.

wx's MainLoop and asyncio's event loop can't share a thread, so
networking runs on a background thread with its own asyncio loop;
NetworkThread bridges the two via run_coroutine_threadsafe + wx.CallAfter.
"""
from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Coroutine
from typing import Any

from iron_front.client.speech.tts import Priority, SpeechEngine
from iron_front.common.crypto import (
    SecureChannel,
    generate_keypair,
    perform_client_handshake,
    read_secure_message,
    send_secure_message,
    trusted_server_key_from_env,
)
from iron_front.common.protocol import Announce, Intent

try:
    import wx

    WX_AVAILABLE = True
except ModuleNotFoundError:
    WX_AVAILABLE = False


class NetworkThread(threading.Thread):
    """Owns the asyncio event loop that talks to the server."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.loop = asyncio.new_event_loop()

    def run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, coro: Coroutine) -> asyncio.Future:
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)


async def authenticate(
    host: str, port: int, kind: str, username: str, password: str
) -> tuple[Any, Any, SecureChannel, Announce | None]:
    """kind is "login" or "register". Returns (reader, writer, channel,
    response) -- a successful response is the server's map catalog and
    the caller owns the connection while the player chooses. The
    handshake runs before any protocol message, since register/login
    intents carry passwords in cleartext otherwise."""
    reader, writer = await asyncio.open_connection(host, port)
    channel = await perform_client_handshake(
        reader, writer, generate_keypair(), trusted_server_key_from_env()
    )
    data = {"username": username, "password": password}
    if kind == "register":
        data["email"] = f"{username}@example.com"
    await send_secure_message(writer, Intent(kind=kind, data=data), channel)
    response = await read_secure_message(reader, channel)
    return reader, writer, channel, response


async def select_map(
    reader: Any, writer: Any, channel: SecureChannel, map_id: str
) -> Announce | None:
    """Request a spawn on one server-advertised map."""
    await send_secure_message(
        writer, Intent(kind="select_map", data={"map_id": map_id}), channel
    )
    response = await read_secure_message(reader, channel)
    return response if isinstance(response, Announce) else None


def map_entry_summary(entry: dict[str, object]) -> str:
    """One screen-reader-friendly briefing for a server catalog row."""
    name = str(entry.get("name", "Unknown map"))
    players = int(entry.get("player_count", 0))
    player_label = "player" if players == 1 else "players"
    width = float(entry.get("width", 0))
    height = float(entry.get("height", 0))
    size = f"{width:g} by {height:g} meters"
    style = str(entry.get("style") or "Open combat")
    description = str(entry.get("description") or "No briefing available.")
    vehicles = entry.get("vehicles", [])
    vehicle_text = ", ".join(str(item) for item in vehicles) if isinstance(vehicles, list) else ""
    if not vehicle_text:
        vehicle_text = "none"
    domains = entry.get("domains", [])
    domain_text = ", ".join(str(item) for item in domains) if isinstance(domains, list) else ""
    domain_clause = f" Domains: {domain_text}." if domain_text else ""
    return (
        f"{name}. {players} {player_label}. {style}. {size}. {description} "
        f"Vehicles: {vehicle_text}.{domain_clause}"
    )


async def send_appeal(
    reader: Any, writer: Any, channel: SecureChannel, username: str, text: str
) -> Announce:
    """File a ban appeal on an already-open (post-"banned") connection --
    the server's pre-auth loop answers with a staff/staff_error announce
    and keeps reading (§5.7: banned players can't log in to appeal)."""
    await send_secure_message(
        writer, Intent(kind="appeal", data={"username": username, "text": text}), channel
    )
    response = await read_secure_message(reader, channel)
    assert isinstance(response, Announce)
    return response


LoginSuccessCallback = Callable[
    [Any, Any, SecureChannel, int, float, float, float, str], None
]
"""Called after authentication and map selection, once spawning succeeds."""

if WX_AVAILABLE:

    MAIN_MENU_ITEMS = [
        "Log In",
        "Register",
        "Set Account",
        "Ops Dashboard",
        "Settings",
        "Quit",
    ]

    class MapSelectionFrame(wx.Frame):
        """Accessible post-login map chooser backed by the server catalog."""

        def __init__(
            self,
            network: NetworkThread,
            speech: SpeechEngine | None,
            reader: Any,
            writer: Any,
            channel: SecureChannel,
            catalog: Announce,
            on_success: LoginSuccessCallback | None,
            parent_frame: wx.Frame | None = None,
        ) -> None:
            super().__init__(None, title="Iron Front - Choose Map")
            self.network = network
            self.speech = speech
            self.reader = reader
            self.writer = writer
            self.channel = channel
            self.on_success = on_success
            self.parent_frame = parent_frame
            self._pending = False
            self.maps = [
                entry
                for entry in catalog.data.get("maps", [])
                if isinstance(entry, dict) and entry.get("id") and entry.get("name")
            ]

            panel = wx.Panel(self)
            sizer = wx.BoxSizer(wx.VERTICAL)
            sizer.Add(wx.StaticText(panel, label="Choose a map to spawn on"), 0, wx.ALL, 5)
            self.map_list = wx.ListBox(
                panel,
                choices=[
                    f"{entry['name']} — {entry.get('player_count', 0)} players — "
                    f"{entry.get('style', 'Open combat')}"
                    for entry in self.maps
                ],
            )
            self.details_ctrl = wx.StaticText(panel, label="")
            self.spawn_button = wx.Button(panel, label="&Spawn")
            self.back_button = wx.Button(panel, label="&Disconnect")
            self.status_ctrl = wx.StaticText(panel, label="")
            self.spawn_button.Bind(wx.EVT_BUTTON, lambda _event: self._spawn())
            self.map_list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _event: self._spawn())
            self.map_list.Bind(wx.EVT_LISTBOX, lambda _event: self._describe_selection())
            self.back_button.Bind(wx.EVT_BUTTON, lambda _event: self._disconnect())
            for control in (
                self.map_list,
                self.details_ctrl,
                self.spawn_button,
                self.back_button,
                self.status_ctrl,
            ):
                sizer.Add(control, 0, wx.ALL | wx.EXPAND, 5)
            panel.SetSizer(sizer)
            self.Fit()
            if self.maps:
                self.map_list.SetSelection(0)
                self.map_list.SetFocus()
                self._describe_selection(prefix=f"Choose from {len(self.maps)} maps. ")
            else:
                self.spawn_button.Disable()
                self._speak("The server has no maps available.")

        def _spawn(self) -> None:
            selection = self.map_list.GetSelection()
            if self._pending or selection == wx.NOT_FOUND:
                return
            self._pending = True
            self.spawn_button.Disable()
            map_entry = self.maps[selection]
            self.status_ctrl.SetLabel(f"Spawning on {map_entry['name']}...")
            self._speak(f"Spawning on {map_entry['name']}...")
            future = self.network.submit(
                select_map(self.reader, self.writer, self.channel, str(map_entry["id"]))
            )
            future.add_done_callback(lambda result: wx.CallAfter(self._on_spawn_done, result))

        def _on_spawn_done(self, future: asyncio.Future) -> None:
            self._pending = False
            self.spawn_button.Enable()
            try:
                response = future.result()
            except OSError as exc:
                self.status_ctrl.SetLabel(f"Spawn failed: {exc}")
                self._speak(f"Spawn failed: {exc}")
                return
            if response is None or response.kind != "welcome":
                reason = response.text if response is not None else "Connection closed"
                self.status_ctrl.SetLabel(reason)
                self._speak(reason)
                return
            if self.on_success is not None:
                self.Hide()
                self.Close()
                self.on_success(
                    self.reader,
                    self.writer,
                    self.channel,
                    response.data["entity_id"],
                    response.data["x"],
                    response.data["y"],
                    response.data["z"],
                    response.data["map_id"],
                )

        def _disconnect(self) -> None:
            self.writer.close()
            if self.parent_frame is not None:
                self.parent_frame.Show()
            else:
                wx.GetApp().ExitMainLoop()
            self.Close()

        def _describe_selection(self, prefix: str = "") -> None:
            selection = self.map_list.GetSelection()
            if selection == wx.NOT_FOUND:
                return
            summary = map_entry_summary(self.maps[selection])
            self.details_ctrl.SetLabel(summary)
            self._speak(prefix + summary)

        def _speak(self, text: str) -> None:
            if self.speech is not None:
                self.speech.output(text, priority=Priority.NORMAL)

    class MainMenuFrame(wx.Frame):
        """First screen shown -- no connection is made until the player
        picks Log In or Register. Buttons are native wx controls added in
        order, so Tab/Shift+Tab traversal between them is wx's default
        behavior, not anything custom -- and each has a proper accessible
        name for free, same as every other native-widget screen here."""

        def __init__(
            self,
            network: NetworkThread,
            speech: SpeechEngine | None,
            host: str = "127.0.0.1",
            port: int = 8765,
            on_success: LoginSuccessCallback | None = None,
            game_name: str = "Iron Front",
            allow_auto_login: bool = True,
        ) -> None:
            super().__init__(None, title=game_name)
            self.network = network
            self.speech = speech
            self.host = host
            self.port = port
            self.on_success = on_success
            self.game_name = game_name
            self.allow_auto_login = allow_auto_login
            self._pending = False
            self.login_frame: LoginFrame | None = None
            self.map_selection_frame: MapSelectionFrame | None = None
            self.set_account_frame: SetAccountFrame | None = None
            self.settings_frame: SettingsFrame | None = None

            panel = wx.Panel(self)
            sizer = wx.BoxSizer(wx.VERTICAL)

            title = wx.StaticText(panel, label=game_name)
            sizer.Add(title, 0, wx.ALL, 5)

            self.buttons: list[wx.Button] = []
            for label in MAIN_MENU_ITEMS:
                button = wx.Button(panel, label=label)
                button.Bind(wx.EVT_BUTTON, self._on_button(label))
                sizer.Add(button, 0, wx.ALL | wx.EXPAND, 5)
                self.buttons.append(button)

            panel.SetSizer(sizer)
            self.Fit()
            self.buttons[0].SetFocus()
            self._speak("Main menu. " + ", ".join(MAIN_MENU_ITEMS))

        def _on_button(self, label: str):
            def handler(_event: wx.CommandEvent) -> None:
                self._on_select(label)

            return handler

        def _on_select(self, label: str) -> None:
            if label == "Log In":
                from iron_front.client.config import ClientConfig

                config = ClientConfig.load()
                if (
                    self.allow_auto_login
                    and config.auto_login
                    and config.username
                    and config.password
                ):
                    self._do_auto_login(config)
                else:
                    self._open_login("login")
            elif label == "Register":
                self._open_login("register")
            elif label == "Set Account":
                self.set_account_frame = SetAccountFrame(self.speech, main_menu=self)
                self.set_account_frame.Show()
                self.Hide()
            elif label == "Ops Dashboard":
                from iron_front.client.ui import ops_dashboard

                if not ops_dashboard.WX_AVAILABLE:
                    self._speak("The ops dashboard needs wx (Windows).")
                    return
                self.dashboard_frame = ops_dashboard.OpsDashboardFrame(
                    self.network, self.speech, self.host, self.port
                )
                self.dashboard_frame.Show()
            elif label == "Settings":
                self.settings_frame = SettingsFrame(self.speech, main_menu=self)
                self.settings_frame.Show()
                self.Hide()
            elif label == "Quit":
                self.Close()

        def _do_auto_login(self, config: Any) -> None:
            if self._pending:
                return
            self._pending = True
            for btn in self.buttons:
                btn.Disable()
            self._speak(f"Logging in as {config.username}...")
            future = self.network.submit(
                authenticate(self.host, self.port, "login", config.username, config.password)
            )
            future.add_done_callback(lambda f: wx.CallAfter(self._on_auto_login_done, f, config))

        def _on_auto_login_done(self, future: asyncio.Future, config: Any) -> None:
            self._pending = False
            for btn in self.buttons:
                btn.Enable()
            try:
                reader, writer, channel, response = future.result()
            except OSError as exc:
                self._speak(f"Connection failed: {exc}. Opening login screen.")
                self._open_login("login")
                return

            if isinstance(response, Announce) and response.kind == "map_list":
                self._speak(f"Welcome back, {config.username}.")
                self._open_map_selection(reader, writer, channel, response)
                return
            if isinstance(response, Announce) and response.kind == "banned":
                self._open_login("login")
                if self.login_frame is not None:
                    self.login_frame.reader = reader
                    self.login_frame.writer = writer
                    self.login_frame.channel = channel
                    self.login_frame._show_banned(response)
                return
            reason = response.text if isinstance(response, Announce) else "Login failed"
            self._speak(f"Login failed: {reason}. Opening login screen.")
            self._open_login("login")

        def _open_map_selection(
            self,
            reader: Any,
            writer: Any,
            channel: SecureChannel,
            catalog: Announce,
        ) -> None:
            self.map_selection_frame = MapSelectionFrame(
                self.network,
                self.speech,
                reader,
                writer,
                channel,
                catalog,
                self.on_success,
                parent_frame=self,
            )
            self.map_selection_frame.Show()
            self.Hide()

        def _open_login(self, mode: str) -> None:
            self.login_frame = LoginFrame(
                self.network,
                self.speech,
                self.host,
                self.port,
                initial_mode=mode,
                main_menu=self,
                on_success=self.on_success,
            )
            self.login_frame.Show()
            self.Hide()

        def _speak(self, text: str) -> None:
            if self.speech is not None:
                self.speech.output(text, priority=Priority.NORMAL)

    class SetAccountFrame(wx.Frame):
        """Configures saved account credentials and auto-login preference
        without logging in or registering over the network."""

        def __init__(
            self,
            speech: SpeechEngine | None,
            main_menu: MainMenuFrame | None = None,
        ) -> None:
            super().__init__(None, title="Iron Front - Set Account")
            self.speech = speech
            self.main_menu = main_menu
            from iron_front.client.config import ClientConfig

            self.config = ClientConfig.load()

            panel = wx.Panel(self)
            self.panel = panel
            sizer = wx.BoxSizer(wx.VERTICAL)

            title = wx.StaticText(panel, label="Set Account Credentials")
            sizer.Add(title, 0, wx.ALL, 5)

            user_label = wx.StaticText(panel, label="&Username")
            self.user_ctrl = wx.TextCtrl(panel, value=self.config.username)
            sizer.Add(user_label, 0, wx.ALL | wx.EXPAND, 5)
            sizer.Add(self.user_ctrl, 0, wx.ALL | wx.EXPAND, 5)

            pass_label = wx.StaticText(panel, label="&Password")
            self.pass_ctrl = wx.TextCtrl(panel, value=self.config.password, style=wx.TE_PASSWORD)
            sizer.Add(pass_label, 0, wx.ALL | wx.EXPAND, 5)
            sizer.Add(self.pass_ctrl, 0, wx.ALL | wx.EXPAND, 5)

            self.auto_login_ctrl = wx.CheckBox(
                panel, label="&Enable auto-login (log in immediately when pressing Log In)"
            )
            self.auto_login_ctrl.SetValue(self.config.auto_login)
            sizer.Add(self.auto_login_ctrl, 0, wx.ALL | wx.EXPAND, 5)

            self.save_button = wx.Button(panel, label="&Save Account")
            self.back_button = wx.Button(panel, label="&Back to Main Menu")
            self.status_ctrl = wx.StaticText(panel, label="")

            self.save_button.Bind(wx.EVT_BUTTON, lambda evt: self._save())
            self.back_button.Bind(wx.EVT_BUTTON, lambda evt: self._back())

            sizer.Add(self.save_button, 0, wx.ALL | wx.EXPAND, 5)
            sizer.Add(self.back_button, 0, wx.ALL | wx.EXPAND, 5)
            sizer.Add(self.status_ctrl, 0, wx.ALL | wx.EXPAND, 5)

            panel.SetSizer(sizer)
            self.Fit()
            self.user_ctrl.SetFocus()
            self._speak("Set Account. Enter username and password.")

        def _save(self) -> None:
            self.config.username = self.user_ctrl.GetValue().strip()
            self.config.password = self.pass_ctrl.GetValue()
            self.config.auto_login = self.auto_login_ctrl.IsChecked()
            self.config.save()
            self.status_ctrl.SetLabel("Account credentials saved.")
            self._speak("Account credentials saved.")
            self._back()

        def _back(self) -> None:
            if self.main_menu is not None:
                self.main_menu.Show()
                self.main_menu.buttons[0].SetFocus()
            self.Close()

        def _speak(self, text: str) -> None:
            if self.speech is not None:
                self.speech.output(text, priority=Priority.NORMAL)

    class SettingsFrame(wx.Frame):
        def __init__(
            self,
            speech: SpeechEngine | None,
            main_menu: MainMenuFrame | None = None,
        ) -> None:
            super().__init__(None, title="Iron Front - Settings")
            self.speech = speech
            self.main_menu = main_menu
            from iron_front.client.config import (
                ClientConfig,
                get_available_audio_devices,
                resolve_output_device_driver_id,
            )

            self.config = ClientConfig.load()
            self.devices = get_available_audio_devices()

            panel = wx.Panel(self)
            self.panel = panel
            sizer = wx.BoxSizer(wx.VERTICAL)

            title = wx.StaticText(panel, label="Client Settings")
            sizer.Add(title, 0, wx.ALL, 5)

            # Username
            user_label = wx.StaticText(panel, label="&Username")
            self.user_ctrl = wx.TextCtrl(panel, value=self.config.username)
            sizer.Add(user_label, 0, wx.ALL | wx.EXPAND, 5)
            sizer.Add(self.user_ctrl, 0, wx.ALL | wx.EXPAND, 5)

            # Password
            pass_label = wx.StaticText(panel, label="&Password")
            self.pass_ctrl = wx.TextCtrl(panel, value=self.config.password, style=wx.TE_PASSWORD)
            sizer.Add(pass_label, 0, wx.ALL | wx.EXPAND, 5)
            sizer.Add(self.pass_ctrl, 0, wx.ALL | wx.EXPAND, 5)

            # Auto-login checkbox
            self.auto_login_ctrl = wx.CheckBox(
                panel, label="&Auto-login on startup (remember credentials)"
            )
            self.auto_login_ctrl.SetValue(self.config.auto_login)
            sizer.Add(self.auto_login_ctrl, 0, wx.ALL | wx.EXPAND, 5)

            # Audio output device
            dev_label = wx.StaticText(panel, label="&Audio Output Device")
            device_names = ["Default System Output"] + [name for _, name in self.devices]
            self.device_ctrl = wx.Choice(panel, choices=device_names)

            selected_idx = 0
            current_driver = resolve_output_device_driver_id(self.config, self.devices)
            if current_driver is not None:
                for idx, (drv_id, _) in enumerate(self.devices):
                    if drv_id == current_driver:
                        selected_idx = idx + 1
                        break
            self.device_ctrl.SetSelection(selected_idx)

            sizer.Add(dev_label, 0, wx.ALL | wx.EXPAND, 5)
            sizer.Add(self.device_ctrl, 0, wx.ALL | wx.EXPAND, 5)

            # Action buttons
            self.save_button = wx.Button(panel, label="&Save Settings")
            self.back_button = wx.Button(panel, label="&Back to Main Menu")

            self.save_button.Bind(wx.EVT_BUTTON, lambda evt: self._save())
            self.back_button.Bind(wx.EVT_BUTTON, lambda evt: self._back())

            sizer.Add(self.save_button, 0, wx.ALL | wx.EXPAND, 5)
            sizer.Add(self.back_button, 0, wx.ALL | wx.EXPAND, 5)

            panel.SetSizer(sizer)
            self.Fit()
            self._speak("Settings menu. Use Tab to move between controls.")

        def _save(self) -> None:
            self.config.username = self.user_ctrl.GetValue().strip()
            self.config.password = self.pass_ctrl.GetValue()
            self.config.auto_login = self.auto_login_ctrl.IsChecked()

            sel = self.device_ctrl.GetSelection()
            if sel == 0 or sel == wx.NOT_FOUND or not self.devices:
                self.config.output_device_name = None
                self.config.output_device_id = None
            else:
                drv_id, drv_name = self.devices[sel - 1]
                self.config.output_device_name = drv_name
                self.config.output_device_id = drv_id

            self.config.save()
            self._speak("Settings saved.")
            self._back()

        def _back(self) -> None:
            if self.main_menu is not None:
                self.main_menu.Show()
                self.main_menu.buttons[0].SetFocus()
            self.Close()

        def _speak(self, text: str) -> None:
            if self.speech is not None:
                self.speech.output(text, priority=Priority.NORMAL)

    class LoginFrame(wx.Frame):
        def __init__(
            self,
            network: NetworkThread,
            speech: SpeechEngine | None,
            host: str = "127.0.0.1",
            port: int = 8765,
            initial_mode: str = "login",
            main_menu: MainMenuFrame | None = None,
            on_success: LoginSuccessCallback | None = None,
        ) -> None:
            title = "Iron Front - Register" if initial_mode == "register" else "Iron Front - Log In"
            super().__init__(None, title=title)
            self.network = network
            self.speech = speech
            self.host = host
            self.port = port
            self.main_menu = main_menu
            self.on_success = on_success
            self.reader = None
            self.writer = None
            self.channel: SecureChannel | None = None
            self.map_selection_frame: MapSelectionFrame | None = None
            self._pending = False
            """Guards against a double-submit (e.g. a screen-reader user
            pressing Enter twice before hearing "...ing in") starting a
            second authenticate() while the first is still in flight --
            if the first succeeds, on_success() tears this frame down
            (README: wx hands off to pygame), and the second's delayed
            wx.CallAfter callback would then touch already-destroyed
            child widgets and crash the whole client (seen live
            2026-08-21: RuntimeError, wrapped C/C++ object ... deleted)."""

            from iron_front.client.config import ClientConfig
            self.config = ClientConfig.load()

            panel = wx.Panel(self)
            self.panel = panel
            sizer = wx.BoxSizer(wx.VERTICAL)

            username_label = wx.StaticText(panel, label="&Username")
            self.username_ctrl = wx.TextCtrl(panel, value=self.config.username)
            password_label = wx.StaticText(panel, label="&Password")
            initial_pw = self.config.password if (self.config.auto_login or self.config.password) else ""
            self.password_ctrl = wx.TextCtrl(panel, value=initial_pw, style=wx.TE_PASSWORD)
            self.auto_login_ctrl = wx.CheckBox(
                panel, label="&Remember credentials and log in automatically"
            )
            self.auto_login_ctrl.SetValue(self.config.auto_login)
            self.status_ctrl = wx.StaticText(panel, label="")
            self.login_button = wx.Button(panel, label="&Log In")
            self.register_button = wx.Button(panel, label="&Register")
            self.back_button = wx.Button(panel, label="&Back to Main Menu")

            for widget in (
                username_label,
                self.username_ctrl,
                password_label,
                self.password_ctrl,
                self.auto_login_ctrl,
                self.login_button,
                self.register_button,
                self.back_button,
                self.status_ctrl,
            ):
                sizer.Add(widget, 0, wx.ALL | wx.EXPAND, 5)
            panel.SetSizer(sizer)
            self.Fit()

            # §5.7 appeal controls -- hidden until a "banned" response
            # reveals them (a visible dead-end box would be a trap for
            # everyone who *isn't* banned).
            self.appeal_label = wx.StaticText(panel, label="&Appeal text")
            self.appeal_ctrl = wx.TextCtrl(panel, style=wx.TE_MULTILINE)
            self.appeal_button = wx.Button(panel, label="&Send Appeal")
            self.appeal_label.Hide()
            self.appeal_ctrl.Hide()
            self.appeal_button.Hide()
            self.appeal_button.Bind(wx.EVT_BUTTON, lambda evt: self._send_appeal())

            self.login_button.Bind(wx.EVT_BUTTON, lambda evt: self._submit("login"))
            self.register_button.Bind(wx.EVT_BUTTON, lambda evt: self._submit("register"))
            self.back_button.Bind(wx.EVT_BUTTON, lambda evt: self._back_to_main_menu())

            for widget in (self.appeal_label, self.appeal_ctrl, self.appeal_button):
                sizer.Add(widget, 0, wx.ALL | wx.EXPAND, 5)

            self.username_ctrl.SetFocus()

        def _back_to_main_menu(self) -> None:
            if self._pending:
                return  # don't tear down the frame out from under an in-flight request
            if self.main_menu is not None:
                self.main_menu.Show()
                self.main_menu.buttons[0].SetFocus()
            self.Close()

        def _submit(self, kind: str) -> None:
            if self._pending:
                return  # already submitting -- see self._pending's docstring
            username = self.username_ctrl.GetValue().strip()
            password = self.password_ctrl.GetValue()
            if not username or not password:
                self._set_status("Enter a username and password first.")
                return
            self._pending = True
            self.login_button.Disable()
            self.register_button.Disable()
            self.back_button.Disable()
            self._set_status(f"{kind.title()}ing in...")
            future = self.network.submit(
                authenticate(self.host, self.port, kind, username, password)
            )
            future.add_done_callback(lambda f: wx.CallAfter(self._on_auth_done, f))

        def _on_auth_done(self, future: asyncio.Future) -> None:
            try:
                reader, writer, channel, response = future.result()
            except OSError as exc:
                self._request_failed(f"Connection failed: {exc}", "Connection failed.")
                return

            if isinstance(response, Announce) and response.kind == "auth_error":
                self._request_failed(
                    f"Login failed: {response.text}", f"Login failed: {response.text}"
                )
                return
            if isinstance(response, Announce) and response.kind == "banned":
                # §5.7: the ban is spoken with its reason and the appeal
                # controls appear right here -- the server keeps this
                # connection open so the appeal goes out on it.
                self._show_banned(response)
                return
            if isinstance(response, Announce) and response.kind == "map_list":
                self.reader, self.writer, self.channel = reader, writer, channel
                self._set_status("Authenticated. Choose a map.")
                self._speak("Connected. Choose a map to spawn on.")
                # Save credentials / auto-login state
                username = self.username_ctrl.GetValue().strip()
                password = self.password_ctrl.GetValue()
                self.config.username = username
                self.config.password = password
                self.config.auto_login = self.auto_login_ctrl.IsChecked()
                self.config.save()
                self.map_selection_frame = MapSelectionFrame(
                    self.network,
                    self.speech,
                    reader,
                    writer,
                    channel,
                    response,
                    self.on_success,
                    parent_frame=self.main_menu,
                )
                self.map_selection_frame.Show()
                self.Hide()
                return
            self._request_failed("Unexpected server response.", None)

        def _show_banned(self, response: Announce) -> None:
            self._pending = False
            self.login_button.Disable()
            self.register_button.Disable()
            self.back_button.Enable()
            self._set_status(response.text)
            self._speak(response.text)
            self.appeal_label.Show()
            self.appeal_ctrl.Show()
            self.appeal_button.Show()
            self.panel.Layout()
            self.Fit()
            self.appeal_ctrl.SetFocus()

        def _send_appeal(self) -> None:
            if self._pending or self.channel is None:
                return
            text = self.appeal_ctrl.GetValue().strip()
            if len(text) < 10:
                self._speak("An appeal needs at least 10 characters of text.")
                return
            self._pending = True
            self.appeal_button.Disable()
            self._speak("Sending appeal...")
            future = self.network.submit(
                send_appeal(
                    self.reader,
                    self.writer,
                    self.channel,
                    self.username_ctrl.GetValue().strip(),
                    text,
                )
            )
            future.add_done_callback(lambda f: wx.CallAfter(self._on_appeal_done, f))

        def _on_appeal_done(self, future: asyncio.Future) -> None:
            self._pending = False
            self.appeal_button.Enable()
            try:
                response = future.result()
            except OSError as exc:
                self._speak(f"Appeal failed: {exc}")
                self._set_status(f"Appeal failed: {exc}")
                return
            self._set_status(response.text)
            self._speak(response.text)

        def _request_failed(self, status_text: str, speech_text: str | None) -> None:
            self._pending = False
            self.login_button.Enable()
            self.register_button.Enable()
            self.back_button.Enable()
            self._set_status(status_text)
            if speech_text is not None:
                self._speak(speech_text)

        def _set_status(self, text: str) -> None:
            self.status_ctrl.SetLabel(text)

        def _speak(self, text: str) -> None:
            if self.speech is not None:
                self.speech.output(text, priority=Priority.NORMAL)


def main(
    host: str = "spacemangaming.vineyard.haus",
    port: int = 5029,
    game_name: str = "Iron Front",
    allow_auto_login: bool = True,
    startup_auto_login: bool = False,
    open_set_account: bool = False,
) -> None:
    if not WX_AVAILABLE:
        raise RuntimeError(
            "wxPython not available on this platform -- the client shell requires Windows"
        )
    from iron_front.client.dll_bootstrap import bootstrap

    bootstrap()

    from iron_front.client.config import ClientConfig

    config = ClientConfig.load()

    network = NetworkThread()
    network.start()

    app = wx.App()
    try:
        speech: SpeechEngine | None = SpeechEngine()
    except RuntimeError:
        speech = None

    login_result: dict[str, Any] = {}
    startup_map_frame: MapSelectionFrame | None = None

    def on_login_success(reader, writer, channel, entity_id, x, y, z, map_id) -> None:
        login_result.update(
            reader=reader,
            writer=writer,
            channel=channel,
            entity_id=entity_id,
            x=x,
            y=y,
            z=z,
            map_id=map_id,
        )
        wx.GetApp().ExitMainLoop()

    if (
        startup_auto_login
        and allow_auto_login
        and config.auto_login
        and config.username
        and config.password
    ):
        if speech is not None:
            speech.output(f"Auto-logging in as {config.username}...", priority=Priority.NORMAL)
        try:
            future = network.submit(
                authenticate(host, port, "login", config.username, config.password)
            )
            reader, writer, channel, response = future.result(timeout=10.0)
            if isinstance(response, Announce) and response.kind == "map_list":
                if speech is not None:
                    speech.output(f"Welcome back, {config.username}.", priority=Priority.NORMAL)
                startup_map_frame = MapSelectionFrame(
                    network,
                    speech,
                    reader=reader,
                    writer=writer,
                    channel=channel,
                    catalog=response,
                    on_success=on_login_success,
                )
                startup_map_frame.Show()
            elif isinstance(response, Announce) and response.kind == "banned":
                if speech is not None:
                    speech.output(f"Account banned: {response.text}", priority=Priority.COMBAT)
            else:
                reason = response.text if isinstance(response, Announce) else "Login failed"
                if speech is not None:
                    speech.output(
                        f"Auto-login failed: {reason}. Opening main menu.",
                        priority=Priority.NORMAL,
                    )
        except Exception as exc:  # noqa: BLE001 -- UI boundary must restore the main menu
            if speech is not None:
                speech.output(
                    f"Auto-login error: {exc}. Opening main menu.", priority=Priority.NORMAL
                )

    if not login_result and startup_map_frame is None:
        frame = MainMenuFrame(
            network,
            speech,
            host,
            port,
            on_success=on_login_success,
            game_name=game_name,
            allow_auto_login=allow_auto_login,
        )
        if open_set_account:
            frame.Show()
            frame._on_select("Set Account")
        else:
            frame.Show()
    if not login_result:
        app.MainLoop()
    # app.MainLoop() returns either because the player quit (login_result
    # stays empty) or a login succeeded (on_login_success populated it and
    # force-exited the loop) -- wx's job is done either way; the actual
    # game screen is pygame's (see client/game/session.py for why).
    if login_result:
        from iron_front.client.game.session import run_game_session

        while login_result:
            catalog = run_game_session(
                network,
                login_result["reader"],
                login_result["writer"],
                login_result["channel"],
                login_result["entity_id"],
                login_result["x"],
                login_result["y"],
                login_result["z"],
                login_result["map_id"],
                speech,
            )
            if catalog is None:
                break
            reader = login_result["reader"]
            writer = login_result["writer"]
            channel = login_result["channel"]
            login_result.clear()
            switch_frame = MapSelectionFrame(
                network,
                speech,
                reader=reader,
                writer=writer,
                channel=channel,
                catalog=catalog,
                on_success=on_login_success,
            )
            switch_frame.Show()
            app.MainLoop()

    network.stop()


if __name__ == "__main__":
    main()
