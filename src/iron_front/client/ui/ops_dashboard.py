"""wx ops dashboard (Phase 6.7, README §8b) -- live metrics, the player
list, and broadcast, over the game's own staff protocol.

The donor's panel was a Flask app on a second port with its own password
and session handling; Iron Front already has authenticated, encrypted,
permission-gated staff connections, so the dashboard is a wx frame that
holds one staff login and polls it -- no second network surface to
secure, and the same "reports_view"/"broadcast" gates apply.

Like the editors: wx-guarded, thin over the tested server handler; on a
dev box without wx the module still imports.
"""
from __future__ import annotations

import logging
from typing import Any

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

    class OpsDashboardFrame(wx.Frame):
        """Polls metrics + players on a timer; broadcast box sends an
        audited, announced message to every connected player."""

        POLL_MS = 5000

        def __init__(
            self,
            network: Any,
            speech: SpeechEngine | None,
            host: str = "127.0.0.1",
            port: int = 8765,
        ) -> None:
            super().__init__(None, title="Iron Front Ops Dashboard")
            self.network = network
            self.speech = speech
            self.host = host
            self.port = port
            self.reader = None
            self.writer = None
            self.channel = None
            self._pending = False
            self._metrics: dict = {}
            self._players: list[dict] = []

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

            sizer.Add(wx.StaticText(panel, label="Metrics (refreshed every 5 seconds)"))
            self.metrics_ctrl = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_READONLY)
            sizer.Add(self.metrics_ctrl, 1, wx.ALL | wx.EXPAND)

            speak_metrics_button = wx.Button(panel, label="&Speak metrics")
            sizer.Add(speak_metrics_button, 0, wx.ALL)
            speak_metrics_button.Bind(wx.EVT_BUTTON, lambda evt: self._speak_metrics())

            sizer.Add(wx.StaticText(panel, label="Players online"))
            self.players_list = wx.ListBox(panel, size=(-1, 140))
            sizer.Add(self.players_list, 1, wx.ALL | wx.EXPAND)
            speak_players_button = wx.Button(panel, label="Spea&k players")
            sizer.Add(speak_players_button, 0, wx.ALL)
            speak_players_button.Bind(wx.EVT_BUTTON, lambda evt: self._speak_players())

            broadcast_row = wx.BoxSizer(wx.HORIZONTAL)
            self.broadcast_ctrl = wx.TextCtrl(panel)
            self.broadcast_button = wx.Button(panel, label="&Broadcast")
            broadcast_row.Add(self.broadcast_ctrl, 1, wx.ALL)
            broadcast_row.Add(self.broadcast_button, 0, wx.ALL)
            sizer.Add(broadcast_row, 0, wx.EXPAND)

            self.status_ctrl = wx.StaticText(panel, label="Not connected.")
            sizer.Add(self.status_ctrl, 0, wx.ALL)

            panel.SetSizer(sizer)
            self.Fit()

            self.connect_button.Bind(wx.EVT_BUTTON, lambda evt: self._connect())
            self.broadcast_button.Bind(wx.EVT_BUTTON, lambda evt: self._broadcast())
            self._timer = wx.Timer(self)
            self.Bind(wx.EVT_TIMER, lambda evt: self._poll(), self._timer)

        # -- narration / status -----------------------------------------

        def _speak(self, text: str) -> None:
            self.status_ctrl.SetLabel(text)
            if self.speech is not None:
                self.speech.output(text, priority=Priority.NORMAL)

        def _speak_metrics(self) -> None:
            if not self._metrics:
                self._speak("No metrics yet.")
                return
            self._speak(
                f"{self._metrics.get('players_online', 0)} players online, "
                f"{self._metrics.get('entities', 0)} entities, "
                f"{self._metrics.get('vehicles', 0)} vehicles, "
                f"up {self._metrics.get('uptime_s', 0)} seconds."
            )

        def _speak_players(self) -> None:
            if not self._players:
                self._speak("Nobody is online.")
                return
            self._speak(
                ", ".join(
                    f"{row['username']}, {row['role']}" + (", frozen" if row["frozen"] else "")
                    for row in self._players
                )
            )

        # -- connection + polling ----------------------------------------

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
            self._speak("Connected. Polling live.")
            self._timer.Start(self.POLL_MS)

        def _poll(self) -> None:
            if self.channel is not None and not self._pending:
                self._request({"action": "metrics"})
                self._request({"action": "players"})

        def _request(self, data: dict) -> None:
            if self._pending or self.channel is None:
                return
            self._pending = True
            reader, writer, channel = self.reader, self.writer, self.channel

            from iron_front.common.protocol import read_secure_message, send_secure_message

            async def exchange() -> Announce:
                await send_secure_message(writer, Intent(kind="ops", data=data), channel)
                return await read_secure_message(reader, channel)

            future = self.network.submit(exchange())
            future.add_done_callback(lambda f: wx.CallAfter(self._on_result, f))

        def _on_result(self, future) -> None:
            self._pending = False
            try:
                response = future.result()
            except OSError:
                self._timer.Stop()
                self._speak("Connection lost.")
                return
            if not (isinstance(response, Announce) and response.kind == "ops_result"):
                return
            data = response.data or {}
            if not data.get("ok"):
                return  # a permission refusal on a poll isn't worth interrupting for
            if data.get("action") == "metrics":
                self._metrics = data.get("metrics", {})
                self.metrics_ctrl.SetValue(
                    "\n".join(f"{key}: {value}" for key, value in sorted(self._metrics.items()))
                )
            elif data.get("action") == "players":
                self._players = data.get("players", [])
                self.players_list.Set(
                    f"{row['username']} ({row['role']}, {row['hp']:.0f} hp)"
                    + (" frozen" if row["frozen"] else "")
                    for row in self._players
                )

        def _broadcast(self) -> None:
            text = self.broadcast_ctrl.GetValue().strip()
            if not text:
                self._speak("Type the announcement first.")
                return
            self._request({"action": "announce", "text": text})
            self.broadcast_ctrl.SetValue("")
            self._speak("Broadcast sent.")
