"""The on-screen way to end a scrolling capture without a keyboard."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QPushButton

from verdiclip.capture.models import ScreenGeometry
from verdiclip.geometry import Point
from verdiclip.platform.capture_exclusion import exclude_from_capture

_MARGIN: Final = 24
_SHEET: Final = """
QPushButton { background: #087F64; color: white; font-size: 15px;
  font-weight: 600; border: none; border-radius: 8px;
  padding: 0 20px; min-height: 48px; }
QPushButton:pressed { background: #075C49; }
"""


class StopButton(QPushButton):
    """Float over the desktop, away from the panel, without taking its focus."""

    def __init__(
        self, *, exclude: Callable[[int], bool] = exclude_from_capture
    ) -> None:
        super().__init__("Stop and keep")
        self._exclude = exclude
        self.setStyleSheet(_SHEET)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

    def show_away_from(self, point: Point, screens: list[ScreenGeometry]) -> bool:
        """Show in the corner opposite physical ``point``; return whether shown.

        A button that would end up in the image is not shown at all.
        """
        if not self._exclude(int(self.winId())):
            return False
        screen = next((s for s in screens if s.physical.contains(point)), None)
        if screen is None:
            return False
        area = screen.logical
        self.setGeometry(
            corner_opposite(
                screen.to_local(point),
                QRect(int(area.x), int(area.y), int(area.width), int(area.height)),
                self.sizeHint().width(),
                self.sizeHint().height(),
            )
        )
        self.show()
        return True


def corner_opposite(local: Point, area: QRect, width: int, height: int) -> QRect:
    """Return a ``width`` by ``height`` rectangle in the corner far from ``local``."""
    left = local.x > area.width() / 2
    top = local.y > area.height() / 2
    x = _MARGIN if left else area.width() - width - _MARGIN
    # Clear of the taskbar and of a maximized window's title bar buttons
    y = 3 * _MARGIN if top else area.height() - height - 3 * _MARGIN
    return QRect(area.x() + x, area.y() + y, width, height)
