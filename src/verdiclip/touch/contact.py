"""What one finger's contact with the screen means."""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QElapsedTimer
from PySide6.QtGui import QGuiApplication, QPointerEvent, QPointingDevice

# Logical pixels, scaled by the monitor touched
TOUCH_SLOP: Final = 12.0  # A finger rolls this far during a tap
HANDLE_REACH: Final = 20.0  # A 40 px target around each handle
TOUCH_HANDLE_PX: Final = 14
# Windows repeats a tap as a mouse click just after the finger lifts. Closing
# or opening a window any sooner would let that click land on the wrong one.
TOUCH_SETTLE_MS: Final = 60


def from_finger(event: QPointerEvent) -> bool:
    """Return True for the mouse events Windows adds for each finger contact.

    Widgets that handle the touch events themselves see these as repeats.
    """
    return event.pointerType() is QPointingDevice.PointerType.Finger


class HoldTimer:
    """Tell a hold from a tap by how long the finger stayed down."""

    def __init__(self) -> None:
        self._timer = QElapsedTimer()

    def start(self) -> None:
        """Note that the finger went down."""
        self._timer.start()

    @property
    def held(self) -> bool:
        """True once the finger has been down as long as a press-and-hold."""
        hold = QGuiApplication.styleHints().mousePressAndHoldInterval()
        return self._timer.isValid() and self._timer.elapsed() >= hold
