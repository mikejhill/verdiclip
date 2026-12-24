"""Touch through Windows itself: injected contacts, not simulated Qt events.

Windows makes real pointer messages of each contact, with the repeated mouse
events and the press-and-hold right-click that simulated tests can only imitate.
It needs no touchscreen. Run on an unlocked desktop, hands off for a minute::

    $env:QT_QPA_PLATFORM = "windows"
    uv run pytest tests/ux/test_touch_native.py --require-interactive-capture
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import sys
import time
from collections.abc import Callable, Iterator
from typing import ClassVar, Final

import pytest
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QWidget
from pytestqt.qtbot import QtBot
from tests.capture.desktop import DesktopSession
from tests.ux.conftest import User
from tests.ux.test_app_journeys import AppFactory
from tests.ux.test_app_journeys import (
    make_app as make_app,  # noqa: PLC0414 - pytest fixture
)

from verdiclip.capture.grabber import MssScreenSource
from verdiclip.capture.models import Capture
from verdiclip.capture.overlay import SelectionOverlay
from verdiclip.editor.canvas import PINCH_STEP, ZOOM_STEP
from verdiclip.editor.tools import ToolId
from verdiclip.geometry import Point
from verdiclip.platform.touch_keyboard import TouchKeyboard
from verdiclip.touch.action_bar import ActionBar

pytestmark = [pytest.mark.ux, pytest.mark.native_desktop]

type Spot = tuple[float, float]

_PT_TOUCH: Final = 2
_IN_CONTACT: Final = 0x2 | 0x4  # In range, in contact
_DOWN: Final = 0x10000 | _IN_CONTACT
_UPDATE: Final = 0x20000 | _IN_CONTACT
_UP: Final = 0x40000
_NO_FEEDBACK: Final = 3
_FRAME_MS: Final = 15


class _PointerInfo(ctypes.Structure):
    """``POINTER_INFO``."""

    _fields_: ClassVar = [
        ("pointerType", ctypes.c_uint32),
        ("pointerId", ctypes.c_uint32),
        ("frameId", ctypes.c_uint32),
        ("pointerFlags", ctypes.c_uint32),
        ("sourceDevice", w.HANDLE),
        ("hwndTarget", w.HWND),
        ("ptPixelLocation", w.POINT),
        ("ptHimetricLocation", w.POINT),
        ("ptPixelLocationRaw", w.POINT),
        ("ptHimetricLocationRaw", w.POINT),
        ("dwTime", w.DWORD),
        ("historyCount", ctypes.c_uint32),
        ("InputData", ctypes.c_int32),
        ("dwKeyStates", w.DWORD),
        ("PerformanceCount", ctypes.c_uint64),
        ("ButtonChangeType", ctypes.c_int),
    ]


class _TouchInfo(ctypes.Structure):
    """``POINTER_TOUCH_INFO``."""

    _fields_: ClassVar = [
        ("pointerInfo", _PointerInfo),
        ("touchFlags", ctypes.c_uint32),
        ("touchMask", ctypes.c_uint32),
        ("rcContact", w.RECT),
        ("rcContactRaw", w.RECT),
        ("orientation", ctypes.c_uint32),
        ("pressure", ctypes.c_uint32),
    ]


class Contacts:
    """Fingers injected into Windows at widget positions."""

    def __init__(self) -> None:
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.InjectTouchInput.argtypes = (
            ctypes.c_uint32,
            ctypes.POINTER(_TouchInfo),
        )
        if not self._user32.InitializeTouchInjection(2, _NO_FEEDBACK):
            raise ctypes.WinError(ctypes.get_last_error())
        self._down: dict[int, tuple[QWidget, Spot]] = {}

    def _send(self, contacts: dict[int, tuple[QWidget, Spot]], flags: int) -> None:
        """Inject one frame and let the application handle it."""
        frame = (_TouchInfo * len(contacts))()
        for info, (finger, (widget, spot)) in zip(frame, contacts.items(), strict=True):
            at = _physical(widget, spot)
            info.pointerInfo.pointerType = _PT_TOUCH
            info.pointerInfo.pointerId = finger
            info.pointerInfo.pointerFlags = flags
            info.pointerInfo.ptPixelLocation = at
        if not self._user32.InjectTouchInput(len(contacts), frame):
            raise ctypes.WinError(ctypes.get_last_error())
        QTest.qWait(_FRAME_MS)

    def down(self, widget: QWidget, *spots: Spot) -> None:
        """Put one finger down for each of ``spots``."""
        self._down = {i: (widget, spot) for i, spot in enumerate(spots)}
        self._send(self._down, _DOWN)

    def move(self, *ends: Spot, steps: int = 12) -> None:
        """Slide every finger to its end."""
        starts = [spot for _, spot in self._down.values()]
        widget = self._down[0][0]
        for step in range(1, steps + 1):
            t = step / steps
            self._down = {
                i: (widget, (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
                for i, (a, b) in enumerate(zip(starts, ends, strict=True))
            }
            self._send(self._down, _UPDATE)

    def rest(self, milliseconds: float) -> None:
        """Hold still; Windows drops a contact that is not refreshed."""
        end = time.monotonic() + milliseconds / 1000
        while time.monotonic() < end:
            self._send(self._down, _UPDATE)

    def up(self) -> None:
        """Lift every finger and wait out the repeated mouse events."""
        down, self._down = self._down, {}
        if down:
            self._send(down, _UP)
            QTest.qWait(150)

    def tap(self, widget: QWidget, spot: Spot, roll: Spot = (0, 0)) -> None:
        """Tap, rolling by ``roll``."""
        self.down(widget, spot)
        self.move((spot[0] + roll[0], spot[1] + roll[1]), steps=2)
        self.up()

    def drag(self, widget: QWidget, start: Spot, end: Spot) -> None:
        """Drag one finger."""
        self.down(widget, start)
        self.move(end)
        self.up()

    def hold(self, widget: QWidget, spot: Spot) -> None:
        """Hold until Windows makes a right-click of it, then lift."""
        self.down(widget, spot)
        interval = QGuiApplication.styleHints().mousePressAndHoldInterval()
        self.rest(interval + 600)
        self.up()


def _physical(widget: QWidget, spot: Spot) -> w.POINT:
    """Return the screen pixel of a widget position.

    Qt keeps a monitor's native corner and scales only distances from it.
    """
    at = widget.mapToGlobal(QPointF(*spot))
    corner = widget.screen().geometry().topLeft()
    scale = widget.screen().devicePixelRatio()
    return w.POINT(
        round(corner.x() + (at.x() - corner.x()) * scale),
        round(corner.y() + (at.y() - corner.y()) * scale),
    )


@pytest.fixture
def contacts(request: pytest.FixtureRequest, qapp: QApplication) -> Iterator[Contacts]:
    """Fingers on the real desktop, or a skip where there is none."""
    del qapp
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        pytest.skip("Requires native Windows Qt; run with QT_QPA_PLATFORM=windows")
    session = DesktopSession.current()
    reason = session.unavailable_reason() if session is not None else None
    if reason is not None:
        if request.config.getoption("--require-interactive-capture"):
            pytest.fail(reason)
        pytest.skip(reason)
    fingers = Contacts()
    yield fingers
    fingers.up()
    popup = QApplication.activePopupWidget()
    if popup is not None:
        popup.close()


@pytest.fixture
def selecting(
    contacts: Contacts, make_app: AppFactory, qtbot: QtBot
) -> tuple[SelectionOverlay, list[Capture]]:
    """The real overlay on the monitor under the pointer, and what it captures."""
    del contacts
    app = make_app(screens=MssScreenSource())
    made: list[Capture] = []
    app.controller.capture.captured.connect(made.append)
    app.controller.capture.capture_region()
    qtbot.waitUntil(lambda: bool(app.controller.capture.overlays))
    screen = QGuiApplication.screenAt(QCursor.pos())
    overlay = next(
        (o for o in app.controller.capture.overlays if o.screen() is screen),
        app.controller.capture.overlays[0],
    )
    qtbot.waitUntil(overlay.isActiveWindow)
    return overlay, made


def _button(bar: ActionBar, label: str, within: QWidget) -> Spot:
    """Return where the button ``label`` is."""
    button = next(b for b in bar.buttons if b.text() == label)
    at = button.mapTo(within, button.rect().center())
    return (at.x(), at.y())


def test_drag_waits_and_captures_on_confirmation(
    contacts: Contacts,
    selecting: tuple[SelectionOverlay, list[Capture]],
    qtbot: QtBot,
) -> None:
    """A dragged area stays until Capture is tapped."""
    overlay, made = selecting
    contacts.drag(overlay, (200, 200), (500, 400))
    assert made == []
    assert overlay.action_bar.isVisible()
    scale = overlay.devicePixelRatioF()
    contacts.tap(overlay, _button(overlay.action_bar, "Capture", overlay))
    qtbot.waitUntil(lambda: len(made) == 1)
    assert made[0].by_touch
    assert made[0].area.width == pytest.approx(300 * scale, abs=4 * scale)


def test_hold_and_rolling_tap_capture_nothing(
    contacts: Contacts, selecting: tuple[SelectionOverlay, list[Capture]]
) -> None:
    """The right-click Windows makes of a hold no longer cancels."""
    overlay, made = selecting
    contacts.hold(overlay, (300, 300))
    assert overlay.isVisible()
    contacts.tap(overlay, (300, 300), roll=(6, 5))
    assert overlay.isVisible()
    assert made == []
    contacts.tap(overlay, _button(overlay.action_bar, "Cancel", overlay))
    QTest.qWait(200)
    assert made == []


@pytest.fixture
def at(user: User) -> Callable[[float, float], Spot]:
    """Map image pixels to viewport positions of an open editor."""

    def map_(x: float, y: float) -> Spot:
        point = user.view_point(x, y)
        return (point.x(), point.y())

    return map_


def test_one_finger_draws_once(
    contacts: Contacts, user: User, at: Callable[[float, float], Spot]
) -> None:
    """The repeated mouse events do not draw a second shape."""
    user.window.activate_tool(ToolId.RECTANGLE)
    contacts.drag(user.window.canvas.viewport(), at(50, 80), at(200, 180))
    (mark,) = user.window.session.document.annotations
    assert mark.bounds.width == pytest.approx(150, abs=8)


def test_pinch_zooms_and_draws_nothing(contacts: Contacts, user: User) -> None:
    """Spreading two fingers doubles the zoom around them."""
    user.window.activate_tool(ToolId.RECTANGLE)
    canvas = user.window.canvas
    canvas.set_zoom(3.0)
    point = canvas.to_image(QPointF(400, 300))
    contacts.down(canvas.viewport(), (350, 300), (450, 300))
    contacts.move((250, 300), (550, 300))
    contacts.up()
    assert canvas.zoom > 5
    assert canvas.to_view(point).x() == pytest.approx(400, abs=6)
    assert user.window.session.document.annotations == ()


def test_hold_opens_one_menu_that_stays(
    contacts: Contacts, user: User, at: Callable[[float, float], Spot], qtbot: QtBot
) -> None:
    """The menu survives the lift, and a tap picks from it."""
    contacts.hold(user.window.canvas.viewport(), at(300, 100))
    qtbot.waitUntil(lambda: QApplication.activePopupWidget() is not None)
    QTest.qWait(300)
    menu = QApplication.activePopupWidget()
    assert isinstance(menu, QMenu)
    canvas = user.window.canvas
    canvas.set_zoom(3.0)
    row = next(a for a in menu.actions() if a.text() == "&Fit to window")
    middle: QPoint = menu.actionGeometry(row).center()
    contacts.tap(menu, (middle.x(), middle.y()))
    qtbot.waitUntil(lambda: canvas.zoom < 3.0)


def test_double_tap_types_in_a_box(
    contacts: Contacts, user: User, at: Callable[[float, float], Spot]
) -> None:
    """A double-tap opens the text editor and leaves it open."""
    viewport = user.window.canvas.viewport()
    user.window.activate_tool(ToolId.RECTANGLE)
    contacts.drag(viewport, at(50, 80), at(200, 180))
    user.window.activate_tool(ToolId.SELECT)
    contacts.tap(viewport, at(125, 130))
    contacts.tap(viewport, at(125, 130))
    QTest.qWait(400)
    assert user.window.canvas.editors.is_open


def test_crop_buttons_apply(
    contacts: Contacts, user: User, at: Callable[[float, float], Spot]
) -> None:
    """Apply crops once and nothing behind the button reacts."""
    viewport = user.window.canvas.viewport()
    user.window.activate_tool(ToolId.CROP)
    contacts.drag(viewport, at(100, 80), at(260, 180))
    (bar,) = viewport.findChildren(ActionBar)
    contacts.tap(viewport, _button(bar, "Apply", viewport))
    crop = user.window.session.document.crop
    assert crop.width == pytest.approx(160, abs=8)
    assert crop.contains(Point(180, 130))


def test_touch_keyboard_can_be_located(
    contacts: Contacts, caplog: pytest.LogCaptureFixture
) -> None:
    """Windows answers where its touch keyboard is."""
    del contacts
    TouchKeyboard().area()
    assert "Cannot locate" not in caplog.text


@pytest.mark.parametrize(("presses", "step"), [(1, PINCH_STEP), (2, ZOOM_STEP)])
def test_ctrl_wheel_is_a_pinch_until_ctrl_repeats(
    contacts: Contacts, user: User, presses: int, step: float
) -> None:
    """Windows' key repeat reaches the editor and restores the mouse's step."""
    del contacts
    canvas = user.window.canvas
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    QCursor.setPos(canvas.viewport().mapToGlobal(canvas.viewport().rect().center()))
    before = canvas.zoom
    try:
        for _ in range(presses):
            user32.keybd_event(0x11, 0x1D, 0, 0)
        QTest.qWait(100)
        user32.mouse_event(0x0800, 0, 0, 120, 0)
        QTest.qWait(100)
    finally:
        user32.keybd_event(0x11, 0x1D, 2, 0)
        QTest.qWait(50)
    assert canvas.zoom == pytest.approx(before * step)
