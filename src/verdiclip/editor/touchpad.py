"""Tell a touchpad pinch from the Ctrl key held over a mouse wheel.

Windows turns a pinch into a Ctrl press, whole wheel notches and a Ctrl
release, all marked as coming from a real keyboard and mouse. What differs is
that the first notch soon follows Ctrl, and that a key held by hand repeats.
"""

from __future__ import annotations

import ctypes.wintypes
from functools import cache
from typing import Final

from PySide6.QtCore import QByteArray, QElapsedTimer, QEvent, Qt
from PySide6.QtGui import QKeyEvent

PINCH_LEAD_MS: Final = 400  # Measured on a precision touchpad: 5 to 150 ms

_WM_KEYDOWN: Final = 0x0100
_VK_CONTROL: Final = 0x11
_WAS_DOWN: Final = 1 << 30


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

    def watch_native(
        self, event_type: QByteArray | bytes | bytearray | memoryview, message: int
    ) -> None:
        """Notice Ctrl repeating, which Qt keeps to itself."""
        if event_type != b"windows_generic_MSG":
            return
        native = ctypes.wintypes.MSG.from_address(int(message))
        if (
            native.message == _WM_KEYDOWN
            and native.wParam == _VK_CONTROL
            and native.lParam & _WAS_DOWN
        ):
            self._pinching = False

    def pinching(self) -> bool:
        """Return True if the wheel turning now, with Ctrl, is a pinch.

        A quick hand passes for a pinch until Ctrl repeats, and a Ctrl press
        sent to another window is unknown here and counts as one. Smaller steps
        are the safer mistake.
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
