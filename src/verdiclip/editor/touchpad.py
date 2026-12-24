"""Tell a touchpad pinch from the Ctrl key held over a mouse wheel.

Windows turns a pinch into a Ctrl press, whole wheel notches and a Ctrl
release, all marked as coming from a real keyboard and mouse. Only the timing
differs: the first notch follows Ctrl sooner than a hand moves on to a wheel.
"""

from __future__ import annotations

from functools import cache
from typing import Final

from PySide6.QtCore import QElapsedTimer, QEvent, Qt
from PySide6.QtGui import QKeyEvent

PINCH_LEAD_MS: Final = 150  # Measured on a precision touchpad: 5 to 70 ms


class HeldControl:
    """Remember when Ctrl went down and what it was pressed for."""

    def __init__(self) -> None:
        self._since = QElapsedTimer()
        self._pinching: bool | None = None

    def watch(self, event: QEvent) -> None:
        """Follow a window's key events and its loss of the keyboard."""
        kind = event.type()
        if kind == QEvent.Type.WindowDeactivate:
            self._forget()
        elif isinstance(event, QKeyEvent) and event.key() == Qt.Key.Key_Control:
            if kind == QEvent.Type.KeyRelease:
                self._forget()
            elif not event.isAutoRepeat():
                self._since.start()
                self._pinching = None

    def pinching(self) -> bool:
        """Return True if the wheel turning now, with Ctrl, is a pinch.

        Decided once per Ctrl press: a pinch may pause, so later gaps say
        nothing. A quick hand can pass for a pinch, and a Ctrl press sent to
        another window is unknown here and counts as one. Smaller steps are the
        safer mistake.
        """
        if self._pinching is None:
            self._pinching = (
                not self._since.isValid() or self._since.elapsed() <= PINCH_LEAD_MS
            )
        return self._pinching

    def _forget(self) -> None:
        """Start over with the next press."""
        self._since.invalidate()
        self._pinching = None


@cache
def held_control() -> HeldControl:
    """Return the app's one tracker: Ctrl may outlast a switch of tab or window."""
    return HeldControl()
