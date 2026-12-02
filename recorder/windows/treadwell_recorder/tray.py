"""The small icon by the clock: its colour and menu say whether the recorder is running, connected,
recording, and how the last call went. Menu: Settings (opens the settings file), Open log, Quit.

  green  connected, waiting for a Call click
  red    recording a call
  amber  making the words or sending, or calls waiting to be sent
  grey   not connected (offline, not set up, or the key was refused): the CRM warns at the Call button

`describe()` is plain text and testable anywhere; pystray and Pillow load only in `Tray`.
"""
from __future__ import annotations

from typing import Callable

from . import APP_NAME
from .machine import Phase, Status

COLORS = {"recording": (201, 42, 42), "busy": (230, 145, 20), "ok": (47, 158, 68), "off": (134, 142, 150)}


def kind(s: Status) -> str:
    if s.phase is Phase.RECORDING:
        return "recording"
    if s.phase in (Phase.TRANSCRIBING, Phase.UPLOADING):
        return "busy"
    if s.connection != "connected":
        return "off"
    return "busy" if s.queued else "ok"


def describe(s: Status) -> tuple[str, list[str]]:
    """(tooltip, menu lines)."""
    if s.phase is Phase.RECORDING:
        doing = "Recording the call with %s" % (s.contact or "a contact")
    elif s.phase is Phase.TRANSCRIBING:
        doing = "Making the words for the call with %s" % (s.contact or "a contact")
    elif s.phase is Phase.UPLOADING:
        doing = "Sending the call"
    else:
        doing = "Running: waiting for a Call click"
    if s.connection == "connected":
        link = "Connected as %s" % (s.person or "you")
    elif s.connection == "offline":
        link = s.problem or "Offline: can't reach the CRM"
    elif s.connection == "unknown":
        link = "Connecting..."
    else:
        link = s.problem or "Not connected"
    lines = [doing, link]
    if s.connection == "connected" and s.problem:
        lines.append(s.problem)
    lines.append("Last call: %s" % s.last_call if s.last_call else "No calls yet")
    if s.queued:
        lines.append("Waiting to send: %d call%s" % (s.queued, "" if s.queued == 1 else "s"))
    tip = "%s: %s" % (APP_NAME, doing if s.connection == "connected" else link)
    return tip[:120], lines


class Tray:
    def __init__(self, on_settings: Callable[[], None], on_open_log: Callable[[], None],
                 on_quit: Callable[[], None]) -> None:
        import pystray
        self._pystray = pystray
        self._status = Status()
        self._kind = ""
        item = pystray.MenuItem

        def line(i):
            return item(lambda _it: (describe(self._status)[1] + ["", "", "", "", ""])[i], None, enabled=False,
                        visible=lambda _it: len(describe(self._status)[1]) > i)

        def quit_(icon, _it):
            on_quit()
            icon.stop()

        menu = pystray.Menu(*(line(i) for i in range(5)), pystray.Menu.SEPARATOR,
                            item("Settings", lambda _i, _t: on_settings()),
                            item("Open log", lambda _i, _t: on_open_log()),
                            item("Quit", quit_))
        self.icon = pystray.Icon("treadwell-call-recorder", self._image("off"), APP_NAME, menu)

    @staticmethod
    def _image(which: str):
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((2, 2, 62, 62), fill=COLORS[which] + (255,))
        d.rectangle((17, 15, 47, 24), fill="white")       # a "T"
        d.rectangle((28, 15, 36, 49), fill="white")
        return img

    def show(self, status: Status) -> None:
        """Called by the worker when the status changes."""
        self._status = status
        k = kind(status)
        if k != self._kind:
            self._kind = k
            self.icon.icon = self._image(k)
        self.icon.title = describe(status)[0]
        try:
            self.icon.update_menu()
        except Exception:  # noqa: BLE001 - the menu redraws when opened anyway
            pass

    def run(self, setup: Callable) -> None:
        self.icon.run(setup=setup)
