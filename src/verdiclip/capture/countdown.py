"""Wait a few seconds before a capture, with the time left on screen."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QPushButton

from verdiclip.platform.capture_exclusion import exclude_from_capture

# The badge goes this long before the capture, so it has left the screen even
# where Windows can't keep it out of captures
CLEAR_MS: Final = 200
_MARGIN: Final = 24
_SHEET: Final = """
QPushButton { background: rgb(23, 27, 26); color: white; font-size: 15px;
  font-weight: 600; border: 1px solid rgb(74, 84, 80); border-radius: 8px;
  padding: 0 20px; min-height: 48px; }
QPushButton:hover { background: rgb(50, 57, 55); }
QPushButton:pressed { background: rgb(74, 84, 80); }
"""


class CountdownBadge(QPushButton):
    """Show the seconds left without taking focus; a click cancels."""

    def __init__(
        self, seconds: int, *, exclude: Callable[[int], bool] = exclude_from_capture
    ) -> None:
        super().__init__()
        self.setStyleSheet(_SHEET)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)  # Round corners
        self.set_seconds(seconds)
        # As wide as its longest text, so it never shifts while counting
        self.setFixedSize(self.sizeHint())
        exclude(int(self.winId()))

    def set_seconds(self, seconds: int) -> None:
        """Show ``seconds`` as the time left."""
        self.setText(f"Capturing in {seconds}  ·  Click to cancel")

    def show_at_top(self, cursor: QPoint) -> None:
        """Show at the top center of the monitor under ``cursor``."""
        screen = QGuiApplication.screenAt(cursor) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.top() + _MARGIN)
        self.show()


class CaptureCountdown(QObject):
    """One delayed capture at a time: count down, then emit ``finished``."""

    finished = Signal()  # The time is up; capture now
    active_changed = Signal(bool)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(parent)
        self._clock = clock
        self._deadline = 0.0
        self._active = False
        self._badge: CountdownBadge | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)

    @property
    def active(self) -> bool:
        """True from ``start`` until the capture is due or cancelled."""
        return self._active

    @property
    def badge(self) -> CountdownBadge | None:
        """Return the on-screen countdown while it shows."""
        return self._badge

    def start(self, seconds: int) -> None:
        """Count down from ``seconds``, starting over if already counting."""
        self._hide_badge()
        self._deadline = self._clock() + seconds
        self._badge = CountdownBadge(seconds)
        self._badge.clicked.connect(self.cancel)
        self._badge.show_at_top(QCursor.pos())
        self._set_active(active=True)
        self._tick()

    def cancel(self) -> None:
        """Stop without capturing."""
        self._timer.stop()
        self._hide_badge()
        self._set_active(active=False)

    def _tick(self) -> None:
        """Update the badge, or finish; sleep until the next change."""
        left = round((self._deadline - self._clock()) * 1000)
        if left <= 0:
            self.cancel()
            self.finished.emit()
            return
        if left <= CLEAR_MS:
            self._hide_badge()
            self._timer.start(left)
            return
        seconds = math.ceil(left / 1000)
        if self._badge is not None:
            self._badge.set_seconds(seconds)
        self._timer.start(left - max((seconds - 1) * 1000, CLEAR_MS))

    def _hide_badge(self) -> None:
        badge, self._badge = self._badge, None
        if badge is not None:
            badge.hide()
            badge.deleteLater()  # It may be the one being clicked

    def _set_active(self, *, active: bool) -> None:
        if active != self._active:
            self._active = active
            self.active_changed.emit(active)
