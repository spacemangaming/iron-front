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
from collections.abc import Coroutine
from typing import Any

from iron_front.client.speech.tts import Priority, SpeechEngine
from iron_front.common.protocol import Announce, Intent, encode, read_message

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
) -> tuple[Any, Any, Announce | None]:
    """kind is "login" or "register". Returns (reader, writer, response) --
    caller owns the connection afterward on success."""
    reader, writer = await asyncio.open_connection(host, port)
    data = {"username": username, "password": password}
    if kind == "register":
        data["email"] = f"{username}@example.com"
    writer.write(encode(Intent(kind=kind, data=data)))
    await writer.drain()
    response = await read_message(reader)
    return reader, writer, response


if WX_AVAILABLE:

    class LoginFrame(wx.Frame):
        def __init__(
            self,
            network: NetworkThread,
            speech: SpeechEngine | None,
            host: str = "127.0.0.1",
            port: int = 8765,
        ) -> None:
            super().__init__(None, title="Iron Front - Login")
            self.network = network
            self.speech = speech
            self.host = host
            self.port = port
            self.reader = None
            self.writer = None

            panel = wx.Panel(self)
            sizer = wx.BoxSizer(wx.VERTICAL)

            username_label = wx.StaticText(panel, label="&Username")
            self.username_ctrl = wx.TextCtrl(panel)
            password_label = wx.StaticText(panel, label="&Password")
            self.password_ctrl = wx.TextCtrl(panel, style=wx.TE_PASSWORD)
            self.status_ctrl = wx.StaticText(panel, label="")
            login_button = wx.Button(panel, label="&Log In")
            register_button = wx.Button(panel, label="&Register")

            for widget in (
                username_label,
                self.username_ctrl,
                password_label,
                self.password_ctrl,
                login_button,
                register_button,
                self.status_ctrl,
            ):
                sizer.Add(widget, 0, wx.ALL | wx.EXPAND, 5)
            panel.SetSizer(sizer)
            self.Fit()

            login_button.Bind(wx.EVT_BUTTON, lambda evt: self._submit("login"))
            register_button.Bind(wx.EVT_BUTTON, lambda evt: self._submit("register"))

            self.username_ctrl.SetFocus()

        def _submit(self, kind: str) -> None:
            username = self.username_ctrl.GetValue().strip()
            password = self.password_ctrl.GetValue()
            if not username or not password:
                self._set_status("Enter a username and password first.")
                return
            self._set_status(f"{kind.title()}ing in...")
            future = self.network.submit(
                authenticate(self.host, self.port, kind, username, password)
            )
            future.add_done_callback(lambda f: wx.CallAfter(self._on_auth_done, f))

        def _on_auth_done(self, future: asyncio.Future) -> None:
            try:
                reader, writer, response = future.result()
            except OSError as exc:
                self._set_status(f"Connection failed: {exc}")
                self._speak("Connection failed.")
                return

            if isinstance(response, Announce) and response.kind == "auth_error":
                self._set_status(f"Login failed: {response.text}")
                self._speak(f"Login failed: {response.text}")
                return
            if isinstance(response, Announce) and response.kind == "welcome":
                self.reader, self.writer = reader, writer
                self._set_status("Connected.")
                self._speak("Connected. Welcome to Iron Front.")
                return
            self._set_status("Unexpected server response.")

        def _set_status(self, text: str) -> None:
            self.status_ctrl.SetLabel(text)

        def _speak(self, text: str) -> None:
            if self.speech is not None:
                self.speech.output(text, priority=Priority.NORMAL)


def main(host: str = "127.0.0.1", port: int = 8765) -> None:
    if not WX_AVAILABLE:
        raise RuntimeError(
            "wxPython not available on this platform -- the client shell requires Windows"
        )
    from iron_front.client.dll_bootstrap import bootstrap

    bootstrap()

    network = NetworkThread()
    network.start()

    app = wx.App()
    try:
        speech: SpeechEngine | None = SpeechEngine()
    except RuntimeError:
        speech = None

    frame = LoginFrame(network, speech, host, port)
    frame.Show()
    app.MainLoop()
    network.stop()


if __name__ == "__main__":
    main()
