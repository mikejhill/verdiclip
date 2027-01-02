"""The countdown badge on a real desktop: not in captures, and menus stay open.

Run with QT_QPA_PLATFORM=windows and nothing else in use.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtGui import QCursor, QImage
from pytestqt.qtbot import QtBot
from tests.capture.test_menu_focus_native import OtherApp
from tests.capture.test_menu_focus_native import (
    other_app as other_app,  # noqa: PLC0414 - pytest fixture
)

from verdiclip.capture.countdown import CaptureCountdown, CountdownBadge
from verdiclip.capture.grabber import MssScreenSource
from verdiclip.capture.models import ScreenGeometry
from verdiclip.geometry import Rect

pytestmark = [pytest.mark.ux, pytest.mark.native_desktop]


def pixels_at(badge: CountdownBadge) -> QImage:
    """Capture the screen where ``badge`` is."""
    scale = ScreenGeometry.from_screen(badge.screen()).scale
    place = badge.geometry()
    return (
        MssScreenSource()
        .freeze()
        .crop(
            Rect(
                place.x() * scale,
                place.y() * scale,
                place.width() * scale,
                place.height() * scale,
            )
        )
    )


def test_badge_is_not_captured_and_leaves_another_apps_menu_open(
    qtbot: QtBot, other_app: OtherApp, tmp_path: Path
) -> None:
    """UX-CAP-23: only the user sees the badge; the menu waits to be captured."""
    QCursor.setPos(600, 500)
    qtbot.waitUntil(other_app.holds_keyboard, timeout=10_000)
    countdown = CaptureCountdown()
    countdown.start(30)
    badge = countdown.badge
    assert badge is not None
    qtbot.waitExposed(badge)
    qtbot.wait(300)  # Let the compositor draw it
    hidden = pixels_at(badge)
    assert other_app.holds_keyboard()

    control = CountdownBadge(30, exclude=lambda _: False)
    qtbot.addWidget(control)
    control.move(badge.pos())
    countdown.cancel()
    qtbot.wait(300)
    empty = pixels_at(control)
    control.show()
    qtbot.waitExposed(control)
    qtbot.wait(300)
    shown = pixels_at(control)
    for name, image in (("hidden", hidden), ("empty", empty), ("shown", shown)):
        image.save(str(tmp_path / f"{name}.png"))

    assert shown != empty  # A badge that isn't kept out does show up
    assert hidden == empty
    assert other_app.holds_keyboard()
