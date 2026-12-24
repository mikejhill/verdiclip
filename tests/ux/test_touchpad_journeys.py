"""Moving around the editor with a touchpad, as Windows reports it.

The deltas and timing follow a recording of a precision touchpad: scrolling is
many small wheel steps, a pinch is Ctrl and whole notches 30 ms later.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
from collections.abc import Callable

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QNativeGestureEvent, QPointingDevice, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from tests.ux.conftest import NO_MODS, User

from verdiclip.editor.canvas import PINCH_STEP, ZOOM_STEP, CanvasView
from verdiclip.editor.touchpad import PINCH_LEAD_MS

pytestmark = pytest.mark.ux

CTRL = Qt.KeyboardModifier.ControlModifier


class Touchpad:
    """Scroll and pinch over image pixel (1500, 1000)."""

    def __init__(self, user: User) -> None:
        self.canvas: CanvasView = user.window.canvas
        self.pointer = QPointF(user.view_point(1500, 1000))

    def wheel(self, dx: int, dy: int, mods: Qt.KeyboardModifier = NO_MODS) -> None:
        """Send one wheel message."""
        viewport = self.canvas.viewport()
        event = QWheelEvent(
            self.pointer,
            QPointF(viewport.mapToGlobal(self.pointer.toPoint())),
            QPoint(0, 0),
            QPoint(dx, dy),
            Qt.MouseButton.NoButton,
            mods,
            Qt.ScrollPhase.NoScrollPhase,
            False,  # noqa: FBT003 — Qt's positional 'inverted'
        )
        QApplication.sendEvent(viewport, event)

    def pinch(self, notches: int, lead: int = 30) -> None:
        """Spread (or with negative ``notches`` close) two fingers."""
        QTest.keyPress(self.canvas, Qt.Key.Key_Control)
        QTest.qWait(lead)
        for _ in range(abs(notches)):
            self.wheel(0, 120 if notches > 0 else -120, CTRL)
        QTest.keyRelease(self.canvas, Qt.Key.Key_Control)


@pytest.fixture
def touchpad(open_editor: Callable[[QImage], User]) -> Touchpad:
    """A touchpad over an image larger than the window, at 100%."""
    large = QImage(3000, 2000, QImage.Format.Format_RGB32)
    large.fill(Qt.GlobalColor.white)
    user = open_editor(large)
    user.shortcut("Ctrl+0")
    return Touchpad(user)


def test_two_fingers_pan_both_ways(touchpad: Touchpad) -> None:
    """UX-NAV-08: small steps add up, and a diagonal moves both ways."""
    h = touchpad.canvas.horizontalScrollBar()
    v = touchpad.canvas.verticalScrollBar()
    left, top = h.value(), v.value()
    for _ in range(40):
        touchpad.wheel(0, -9)
        touchpad.wheel(-9, 0)
    assert v.value() - top == pytest.approx(216, abs=2)
    assert h.value() - left == pytest.approx(216, abs=2)
    assert touchpad.canvas.zoom == 1.0


@pytest.mark.parametrize("notches", [15, -12])
def test_pinch_zooms_gently_at_the_pointer(touchpad: Touchpad, notches: int) -> None:
    """UX-NAV-08: a full pinch zooms a few times over, not to the limit."""
    canvas = touchpad.canvas
    before = canvas.to_image(touchpad.pointer)
    touchpad.pinch(notches)
    assert canvas.zoom == pytest.approx(PINCH_STEP**notches)
    if notches > 0:
        assert canvas.to_image(touchpad.pointer).distance_to(before) < 1.5


def test_ctrl_wheel_after_a_pinch_keeps_its_step(touchpad: Touchpad) -> None:
    """UX-NAV-01: Ctrl held by hand still zooms a mouse wheel's full step."""
    touchpad.pinch(2)
    before = touchpad.canvas.zoom
    touchpad.pinch(1, lead=PINCH_LEAD_MS + 50)
    assert touchpad.canvas.zoom == pytest.approx(before * ZOOM_STEP)


@pytest.mark.parametrize(
    ("message", "key", "flags", "step"),
    [
        (0x0100, 0x11, 0x401D0001, ZOOM_STEP),
        (0x0100, 0x11, 0x001D0001, PINCH_STEP),  # The first press
        (0x0100, 0x41, 0x401E0001, PINCH_STEP),  # Another key
        (0x0101, 0x11, 0xC01D0001, PINCH_STEP),  # A release
    ],
)
def test_ctrl_repeating_ends_the_small_steps(
    touchpad: Touchpad, message: int, key: int, flags: int, step: float
) -> None:
    """UX-NAV-01: a wheel turned right after Ctrl soon zooms its full step."""
    QTest.keyPress(touchpad.canvas, Qt.Key.Key_Control)
    touchpad.wheel(0, 120, CTRL)
    before = touchpad.canvas.zoom
    native = ctypes.wintypes.MSG(None, message, key, flags)
    window = touchpad.canvas.window()
    address = ctypes.addressof(native)
    assert window.nativeEvent(b"other", address) == (False, 0)
    assert window.nativeEvent(b"windows_generic_MSG", address) == (False, 0)
    touchpad.wheel(0, 120, CTRL)
    assert touchpad.canvas.zoom == pytest.approx(before * step)
    QTest.keyRelease(touchpad.canvas, Qt.Key.Key_Control)


def test_ctrl_pressed_elsewhere_zooms_gently(touchpad: Touchpad) -> None:
    """UX-NAV-08: over a window without the keyboard, a pinch is still gentle."""
    QTest.keyPress(touchpad.canvas, Qt.Key.Key_Control)
    QTest.qWait(PINCH_LEAD_MS + 50)
    QApplication.sendEvent(
        touchpad.canvas.window(), QEvent(QEvent.Type.WindowDeactivate)
    )
    touchpad.wheel(0, 120, CTRL)
    assert touchpad.canvas.zoom == pytest.approx(PINCH_STEP)


@pytest.mark.parametrize(
    ("gesture", "zoom"),
    [
        (Qt.NativeGestureType.ZoomNativeGesture, 1.2),
        (Qt.NativeGestureType.RotateNativeGesture, 1.0),
    ],
)
def test_native_pinch_zooms(
    touchpad: Touchpad, gesture: Qt.NativeGestureType, zoom: float
) -> None:
    """UX-NAV-08: a pinch Qt reports itself zooms by what the fingers did."""
    at = touchpad.pointer
    event = QNativeGestureEvent(
        gesture, QPointingDevice.primaryPointingDevice(), 2, at, at, at, 0.2, QPointF()
    )
    QApplication.sendEvent(touchpad.canvas.viewport(), event)
    assert touchpad.canvas.zoom == pytest.approx(zoom)
