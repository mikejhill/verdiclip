"""The overlays ask Windows for the keyboard, which Qt alone may not get."""

from __future__ import annotations

import logging

import pytest
from PySide6.QtGui import QGuiApplication
from pytestqt.qtbot import QtBot
from tests.ux.test_app_journeys import FakeHotkeys
from tests.ux.test_capture_journeys import FakeDesktop, FakeWindows

from verdiclip.capture.overlay import take_foreground
from verdiclip.capture.scroll_selection import ScrollSelection
from verdiclip.capture.service import CaptureService
from verdiclip.platform.hotkeys import HotkeyService


class Foreground:
    """Windows' side of a focus change, which it may refuse."""

    def __init__(self, *, granted: bool = True) -> None:
        self._granted = granted
        self.asked: list[int] = []

    def take(self, handle: int) -> bool:
        """Record the window asking and answer."""
        self.asked.append(handle)
        return self._granted


def test_universal_capture_takes_the_foreground(qtbot: QtBot) -> None:
    """UX-CAP-16: the overlay under the pointer asks for the keyboard."""
    foreground = Foreground()
    service = CaptureService(
        FakeDesktop(), FakeWindows(), take_foreground=foreground.take
    )

    service.capture_region(freeze_first=True)
    qtbot.waitUntil(lambda: bool(service.overlays))

    assert foreground.asked == [int(service.overlays[0].winId())]
    service.cancel()


def test_scrolling_chooser_takes_the_foreground(qtbot: QtBot) -> None:
    """UX-CAP-17: the point chooser asks for the keyboard too."""
    del qtbot
    foreground = Foreground()
    hotkeys = HotkeyService(FakeHotkeys())
    scrolling = ScrollSelection(
        FakeDesktop(), FakeWindows(), hotkeys, take_foreground=foreground.take
    )

    scrolling.capture()

    assert foreground.asked == [int(scrolling.overlays[0].winId())]
    scrolling.cancel()
    hotkeys.close()


def test_refused_foreground_keeps_the_selection(
    qtbot: QtBot, caplog: pytest.LogCaptureFixture
) -> None:
    """The mouse still works without the keyboard, so the capture goes on."""
    service = CaptureService(
        FakeDesktop(), FakeWindows(), take_foreground=Foreground(granted=False).take
    )

    with caplog.at_level(logging.WARNING):
        service.capture_region(freeze_first=True)
        qtbot.waitUntil(lambda: bool(service.overlays))

    assert service.is_selecting
    assert "kept the keyboard" in caplog.text
    service.cancel()


def test_windowless_qt_platforms_need_no_foreground(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Offscreen windows have no Windows handle to bring forward."""
    monkeypatch.setattr(QGuiApplication, "platformName", lambda: "offscreen")

    assert take_foreground(1)
