"""Keys reach the capture overlay while another app has a menu open.

Needs a real Windows desktop and sends it real key presses; run with
QT_QPA_PLATFORM=windows and nothing else in use.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtGui import QCursor
from pytestqt.qtbot import QtBot
from tests.capture.test_capture_native import NativeRun
from tests.ux.test_capture_journeys import FakeWindows

from verdiclip.capture.grabber import MssScreenSource
from verdiclip.capture.service import CaptureService

pytestmark = [pytest.mark.ux, pytest.mark.native_desktop]

_VK_RETURN, _VK_DOWN = 0x0D, 0x28


class OtherApp:
    """A separate process with a native menu open."""

    def __init__(self) -> None:
        self._user32 = ctypes.WinDLL("user32")
        self._user32.FindWindowW.restype = ctypes.c_void_p
        self._user32.GetForegroundWindow.restype = ctypes.c_void_p
        self._title = f"VerdiClip menu owner {os.getpid()}"
        script = Path(__file__).with_name("menu_owner.py")
        self._process = subprocess.Popen(  # noqa: S603 - this Python, our script
            [sys.executable, str(script), self._title]
        )

    def menu_open(self) -> bool:
        """Return whether a native menu is on screen."""
        menu = self._user32.FindWindowW("#32768", None)
        return bool(menu and self._user32.IsWindowVisible(ctypes.c_void_p(menu)))

    def holds_keyboard(self) -> bool:
        """Return whether keys go to this app's menu, not another window."""
        title = ctypes.create_unicode_buffer(100)
        foreground = ctypes.c_void_p(self._user32.GetForegroundWindow())
        self._user32.GetWindowTextW(foreground, title, len(title))
        return self.menu_open() and str(title.value) == self._title

    def press(self, key: int) -> None:
        """Press and release ``key`` as the keyboard would."""
        self._user32.keybd_event(key, 0, 0, 0)
        self._user32.keybd_event(key, 0, 2, 0)

    def close(self) -> None:
        """End the process."""
        self._process.kill()
        self._process.wait()


@pytest.fixture
def other_app(request: pytest.FixtureRequest) -> Iterator[OtherApp]:
    """Another app, if this is a real desktop."""
    NativeRun.require_desktop(request)
    app = OtherApp()
    yield app
    app.close()


def test_keyboard_sets_the_first_corner_over_another_apps_menu(
    qtbot: QtBot, other_app: OtherApp
) -> None:
    """UX-CAP-16: arrows move and Enter presses, without clicking first."""
    service = CaptureService(MssScreenSource(), FakeWindows())
    QCursor.setPos(600, 300)
    qtbot.waitUntil(other_app.holds_keyboard, timeout=10_000)
    try:
        service.capture_region(freeze_first=True)
        qtbot.waitUntil(lambda: bool(service.overlays))
        shared = service.overlays[0].shared
        start = shared.pointer
        assert start is not None
        qtbot.waitUntil(lambda: not other_app.menu_open())

        other_app.press(_VK_DOWN)
        qtbot.waitUntil(
            lambda: shared.pointer is not None and shared.pointer.y == start.y + 1
        )
        other_app.press(_VK_RETURN)
        qtbot.waitUntil(lambda: shared.pressed)
        qtbot.wait(100)  # A late focus change would cancel the selection

        assert service.is_selecting
    finally:
        service.cancel()
