"""On-screen buttons that stand in for Enter, Esc and modifier keys.

Plain child widgets, not a menu: an open popup takes the input the capture
needs and cancels it.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from typing import Final, override

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QFrame, QGridLayout, QPushButton, QWidget

from verdiclip.touch.contact import from_finger

BUTTON_HEIGHT: Final = 48
_BUTTON_WIDTH: Final = 88
_GAP: Final = 8
_SHEET: Final = f"""
QFrame#touchActions {{ background: rgb(32, 32, 32); border: 1px solid rgb(96, 96, 96);
  border-radius: 8px; }}
QPushButton {{ min-height: {BUTTON_HEIGHT}px; min-width: {_BUTTON_WIDTH}px;
  max-height: {BUTTON_HEIGHT}px; padding: 0 12px; border: none; border-radius: 6px;
  background: rgb(58, 58, 58); color: white; font-size: 15px; }}
QPushButton:pressed {{ background: rgb(88, 88, 88); }}
QPushButton[primary="true"] {{ background: rgb(0, 120, 215); font-weight: 600; }}
QPushButton[primary="true"]:pressed {{ background: rgb(0, 90, 165); }}
"""


@dataclass(frozen=True, slots=True)
class BarAction:
    """One button."""

    label: str
    run: Callable[[], None]
    primary: bool = False


class _Side(Enum):
    """Where the bar sits relative to what it belongs to."""

    BELOW = auto()
    ABOVE = auto()
    INSIDE = auto()


class _BarButton(QPushButton):
    """A button the overlay presses for a finger, and Qt for a mouse."""

    def __init__(self, action: BarAction, parent: QWidget) -> None:
        super().__init__(action.label, parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # Enter and Esc stay the overlay's
        self.setProperty("primary", action.primary)
        self.clicked.connect(lambda _checked=False: action.run())

    @override
    def mousePressEvent(self, e: QMouseEvent) -> None:
        # Windows repeats a tap as a mouse click after the finger lifts, which
        # would press whatever button has just appeared under it
        if not from_finger(e):
            super().mousePressEvent(e)

    @override
    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        if not from_finger(e):
            super().mouseReleaseEvent(e)


class ActionBar(QFrame):
    """A row of touch-sized buttons, wrapped where the monitor is too narrow."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._host = parent
        self.setObjectName("touchActions")
        self.setStyleSheet(_SHEET)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._buttons: list[_BarButton] = []
        self._held: _BarButton | None = None
        self._room = QSize()
        self._placed: tuple[QRect, QRect] | None = None
        self._side = _Side.BELOW
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(_GAP, _GAP, _GAP, _GAP)
        self._grid.setSpacing(_GAP)
        self.hide()

    @property
    def buttons(self) -> tuple[QPushButton, ...]:
        """Return the buttons shown, in order."""
        return tuple(self._buttons)

    def set_actions(self, actions: Sequence[BarAction]) -> None:
        """Replace the buttons."""
        self._held = None
        for button in self._buttons:
            self._grid.removeWidget(button)
            button.hide()
            button.deleteLater()  # It may be the one being clicked
        self._buttons = [_BarButton(action, self) for action in actions]
        self._arrange(self._host.size())

    def _arrange(self, room: QSize) -> None:
        """Lay the buttons out in as few even rows as fit ``room``."""
        count = len(self._buttons)
        for rows in range(1, count + 1):
            across = math.ceil(count / rows)
            for index, button in enumerate(self._buttons):
                self._grid.addWidget(button, index // across, index % across)
                button.show()
            self._grid.activate()
            if self.sizeHint().width() <= room.width():
                break
        self._room = room
        self.resize(self.sizeHint())

    def place(self, beside: QRect, within: QRect) -> None:
        """Sit below ``beside``, else above it, else inside its bottom edge.

        Other buttons for the same place stay on the side the first ones took,
        so a longer list never jumps across the selection.
        """
        if within.size() != self._room:
            self._arrange(within.size())
        if self._placed != (beside, within):
            self._placed = (QRect(beside), QRect(within))
            self._side = self._side_for(beside, within)
        x = beside.center().x() - self.width() // 2
        x = min(max(x, within.left() + _GAP), within.right() - self.width() - _GAP)
        y = {
            _Side.BELOW: beside.bottom() + _GAP,
            _Side.ABOVE: beside.top() - _GAP - self.height(),
            _Side.INSIDE: beside.bottom() - _GAP - self.height(),
        }[self._side]
        y = min(y, within.bottom() - _GAP - self.height())
        self.move(max(x, within.left()), max(y, within.top()))

    def _side_for(self, beside: QRect, within: QRect) -> _Side:
        """Return the first side with room for the bar."""
        needed = self.height() + _GAP
        if beside.bottom() + needed <= within.bottom() - _GAP:
            return _Side.BELOW
        if beside.top() - needed >= within.top() + _GAP:
            return _Side.ABOVE
        return _Side.INSIDE

    # A finger, forwarded by the overlay in overlay coordinates

    def finger_down(self, at: QPoint) -> bool:
        """Hold the button under ``at``; return True if the bar was touched."""
        if not self.isVisible() or not self.geometry().contains(at):
            return False
        self._held = self._button_at(at)
        if self._held is not None:
            self._held.setDown(True)
        return True

    def finger_moved(self, at: QPoint) -> None:
        """Show whether lifting at ``at`` would press the held button."""
        if self._held is not None:
            self._held.setDown(self._button_at(at) is self._held)

    def finger_up(self, at: QPoint) -> QPushButton | None:
        """Let go; return the button to click if the finger is still on it."""
        held, self._held = self._held, None
        if held is None:
            return None
        held.setDown(False)
        return held if self._button_at(at) is held else None

    def _button_at(self, at: QPoint) -> _BarButton | None:
        local = at - self.pos()
        return next((b for b in self._buttons if b.geometry().contains(local)), None)

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Keep clicks between the buttons from starting a new selection."""
        event.accept()
