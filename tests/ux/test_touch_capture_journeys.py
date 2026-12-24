"""Capturing with a finger: select, adjust, confirm."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from itertools import groupby
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import (
    QCursor,
    QGuiApplication,
    QMouseEvent,
    QPointingDevice,
    QTouchEvent,
)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton
from pytestqt.qtbot import QtBot
from tests.ux.test_app_journeys import AppFactory
from tests.ux.test_app_journeys import (
    make_app as make_app,  # noqa: PLC0414 - pytest fixture
)
from tests.ux.test_capture_journeys import CaptureOf, FakeDesktop, FakeWindows
from tests.ux.test_capture_journeys import (
    desktop as desktop,  # noqa: PLC0414 - pytest fixture
)
from tests.ux.test_capture_journeys import (
    service as service,  # noqa: PLC0414 - pytest fixture
)
from tests.ux.test_capture_journeys import (
    windows as windows,  # noqa: PLC0414 - pytest fixture
)
from tests.ux.test_scrolling_journeys import prepare, tall_image

from verdiclip.capture import overlay as overlay_module
from verdiclip.capture.gestures import ClickOutput
from verdiclip.capture.models import Capture, CaptureMode
from verdiclip.capture.overlay import SelectionOverlay
from verdiclip.capture.scrolling import ScrollResult
from verdiclip.capture.service import CaptureService
from verdiclip.capture.stop_button import StopButton
from verdiclip.capture.touch import place_readout
from verdiclip.geometry import Point, Rect
from verdiclip.settings import TouchControls
from verdiclip.touch.contact import TOUCH_SETTLE_MS

pytestmark = pytest.mark.ux

type Spot = tuple[int, int]


class Finger:
    """Touch an overlay the way Windows reports it.

    Each contact also arrives as mouse events from the touchscreen once the
    finger lifts, which must change nothing.
    """

    _device: QPointingDevice | None = None

    def __init__(self, qtbot: QtBot, overlay: SelectionOverlay) -> None:
        self._qtbot = qtbot
        self.overlay = overlay
        if Finger._device is None:
            Finger._device = QTest.createTouchDevice()
        self._touchscreen = Finger._device

    def down(self, at: Spot, finger: int = 0) -> None:
        """Put a finger down."""
        QTest.touchEvent(self.overlay, self._touchscreen).press(
            finger, QPoint(*at), self.overlay
        ).commit()

    def move(self, *path: Spot) -> None:
        """Slide the finger."""
        for at in path:
            QTest.touchEvent(self.overlay, self._touchscreen).move(
                0, QPoint(*at), self.overlay
            ).commit()

    def up(self, at: Spot) -> None:
        """Lift the finger, then repeat it as a click like Windows does."""
        QTest.touchEvent(self.overlay, self._touchscreen).release(
            0, QPoint(*at), self.overlay
        ).commit()
        self.repeat_as_mouse(at, Qt.MouseButton.LeftButton)

    def repeat_as_mouse(self, at: Spot, button: Qt.MouseButton) -> None:
        """Send the mouse click Windows makes of a touch."""
        spot = QPointF(*at)
        for kind, held in (
            (QEvent.Type.MouseButtonPress, button),
            (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
        ):
            target = self.overlay.childAt(spot.toPoint()) or self.overlay
            QApplication.sendEvent(
                target,
                QMouseEvent(
                    kind,
                    QPointF(target.mapFrom(self.overlay, spot.toPoint())),
                    QPointF(self.overlay.mapToGlobal(spot.toPoint())),
                    button,
                    held,
                    Qt.KeyboardModifier.NoModifier,
                    self._touchscreen,
                ),
            )

    def tap(self, at: Spot, roll: Spot = (0, 0)) -> None:
        """Tap, with the finger rolling by ``roll``."""
        end = (at[0] + roll[0], at[1] + roll[1])
        self.down(at)
        if roll != (0, 0):
            self.move(end)
        self.up(end)

    def drag(self, start: Spot, end: Spot) -> None:
        """Drag and lift."""
        self.down(start)
        self.move(((start[0] + end[0]) // 2, (start[1] + end[1]) // 2), end)
        self.up(end)

    def labels(self) -> list[str]:
        """Return the buttons on screen."""
        bar = self.overlay.action_bar
        return [b.text() for b in bar.buttons] if bar.isVisible() else []

    def press(self, label: str) -> None:
        """Tap the button ``label``."""
        button = self.button(label)
        spot = button.mapTo(self.overlay, button.rect().center())
        self.tap((spot.x(), spot.y()))

    def button(self, label: str) -> QPushButton:
        """Return the visible button ``label``."""
        return next(b for b in self.overlay.action_bar.buttons if b.text() == label)

    def area(self) -> Rect | None:
        """Return the drawn area waiting for confirmation."""
        picked = self.overlay.shared.touch.picked
        return picked.area if picked is not None else None


@pytest.fixture
def finger(service: CaptureService, qtbot: QtBot) -> Finger:
    """A finger over an open universal capture, the mouse resting elsewhere."""
    QCursor.setPos(QPoint(20, 700))
    service.capture_region()
    qtbot.waitUntil(lambda: bool(service.overlays))
    return Finger(qtbot, service.overlays[0])


@pytest.fixture
def outcomes(service: CaptureService) -> list[str]:
    """What the capture did."""
    seen: list[str] = []
    service.captured.connect(lambda _: seen.append("captured"))
    service.cancelled.connect(lambda: seen.append("cancelled"))
    service.scroll_requested.connect(lambda *_: seen.append("scroll"))
    return seen


def settle(qtbot: QtBot) -> None:
    """Outlast the pause between a tap and what it does."""
    qtbot.wait(TOUCH_SETTLE_MS * 2)


@pytest.mark.parametrize("roll", [(0, 0), (6, 1), (6, 5), (-8, 8)])
def test_tap_selects_the_window_and_waits(
    finger: Finger, outcomes: list[str], qtbot: QtBot, roll: Spot
) -> None:
    """UX-TCH-01: a tap, even a rolling one, selects; nothing is captured yet."""
    before = finger.overlay.grab().toImage().pixelColor(300, 200)

    finger.tap((200, 200), roll)

    settle(qtbot)
    assert outcomes == []
    assert finger.labels() == ["Cancel", "More", "Capture"]
    shown = finger.overlay.grab().toImage().pixelColor(300, 200)
    assert shown.lightness() > before.lightness(), "the window should be undimmed"


def test_capture_button_takes_the_selected_window(
    finger: Finger, service: CaptureService, qtbot: QtBot
) -> None:
    """UX-TCH-01: Capture delivers the window that was tapped."""
    finger.tap((200, 200))

    with qtbot.waitSignal(service.captured) as signal:
        finger.press("Capture")

    capture = CaptureOf.signal(signal)
    assert (capture.mode, capture.title) == (CaptureMode.WINDOW, "Dialog")
    assert capture.area == Rect(120, 120, 200, 150)
    assert not service.is_selecting


def test_second_tap_on_the_window_captures_it(
    finger: Finger, service: CaptureService, outcomes: list[str], qtbot: QtBot
) -> None:
    """UX-TCH-01: a second tap confirms; a tap on another window reselects."""
    finger.tap((200, 200))
    finger.tap((500, 80))
    settle(qtbot)
    assert outcomes == []

    with qtbot.waitSignal(service.captured) as signal:
        finger.tap((520, 90))

    assert CaptureOf.signal(signal).title == "Editor"


def test_tap_off_every_window_selects_the_monitor(
    finger: Finger, service: CaptureService, qtbot: QtBot
) -> None:
    """UX-TCH-01: with no window under the finger, the monitor is selected."""
    finger.tap((20, 20))
    with qtbot.waitSignal(service.captured) as signal:
        finger.press("Capture")
    screen = finger.overlay.screen_geometry.physical
    assert CaptureOf.signal(signal).area == screen


def test_dragged_area_waits_and_can_be_adjusted(
    finger: Finger, service: CaptureService, outcomes: list[str], qtbot: QtBot
) -> None:
    """UX-TCH-02: lifting keeps the area; handles and the inside adjust it."""
    finger.drag((300, 200), (500, 350))
    settle(qtbot)
    assert outcomes == []
    assert finger.area() == Rect(300, 200, 200, 150)

    # 9 px off the corner: the corner keeps that distance from the finger
    finger.drag((507, 356), (527, 366))
    assert finger.area() == Rect(300, 200, 220, 160)
    finger.drag((410, 280), (440, 270))  # Inside: moves
    assert finger.area() == Rect(330, 190, 220, 160)
    finger.tap((440, 270), (5, 5))  # A wobbly tap inside moves nothing
    assert finger.area() == Rect(330, 190, 220, 160)

    with qtbot.waitSignal(service.captured) as signal:
        finger.press("Capture")
    capture = CaptureOf.signal(signal)
    assert capture.mode is CaptureMode.REGION
    assert (capture.image.width(), capture.image.height()) == (220, 160)


def test_drag_outside_starts_over_and_a_sliver_does_not(finger: Finger) -> None:
    """UX-TCH-02: a new drag replaces the area; one with no height is ignored."""
    finger.drag((300, 200), (400, 300))
    finger.drag((500, 400), (600, 400))
    assert finger.area() == Rect(300, 200, 100, 100)
    finger.drag((500, 400), (600, 450))
    assert finger.area() == Rect(500, 400, 100, 50)


def test_hold_does_not_cancel(
    finger: Finger, outcomes: list[str], qtbot: QtBot
) -> None:
    """UX-TCH-03: Windows turns a hold into a right-click; it does nothing."""
    finger.down((200, 200))
    finger.repeat_as_mouse((200, 200), Qt.MouseButton.RightButton)
    settle(qtbot)
    assert outcomes == []
    assert finger.overlay.isVisible()


@pytest.mark.parametrize("at", [(200, 200), (500, 80), (20, 20)])
def test_lifting_after_a_hold_leaves_the_selection(
    finger: Finger,
    outcomes: list[str],
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    at: Spot,
) -> None:
    """UX-TCH-03: a hold is not a second tap, nor a tap on something else."""
    finger.tap((200, 200))
    before = finger.overlay.shared.touch.picked
    hints = Mock(mousePressAndHoldInterval=lambda: 30)
    monkeypatch.setattr(QGuiApplication, "styleHints", lambda: hints)
    finger.down(at)
    qtbot.wait(50)
    finger.up(at)
    settle(qtbot)
    assert outcomes == []
    assert finger.overlay.shared.touch.picked == before


def test_second_finger_changes_nothing(finger: Finger) -> None:
    """UX-TCH-03: the first finger keeps control of the area."""
    finger.down((300, 200))
    finger.move((400, 300))
    touch = QTest.touchEvent(finger.overlay, finger._touchscreen)
    touch.stationary(0).press(1, QPoint(50, 50), finger.overlay).commit()
    touch = QTest.touchEvent(finger.overlay, finger._touchscreen)
    touch.stationary(0).move(1, QPoint(90, 90), finger.overlay).commit()
    assert finger.area() == Rect(300, 200, 100, 100)


@pytest.mark.parametrize("picked", [False, True])
def test_cancel_button_closes_the_overlay(
    finger: Finger,
    service: CaptureService,
    outcomes: list[str],
    qtbot: QtBot,
    picked: bool,  # noqa: FBT001 - test case
) -> None:
    """UX-TCH-04: Cancel is offered after any touch, with or without a selection."""
    finger.drag((200, 200), (300, 300 if picked else 200))
    assert ("Capture" in finger.labels()) is picked
    with qtbot.waitSignal(service.cancelled):
        finger.press("Cancel")
    assert outcomes == ["cancelled"]
    assert not service.is_selecting


def test_sliding_off_a_button_spares_it(
    finger: Finger, outcomes: list[str], qtbot: QtBot
) -> None:
    """UX-TCH-04: a finger that leaves the button before lifting presses nothing."""
    finger.tap((200, 200))
    button = finger.button("Cancel")
    spot = button.mapTo(finger.overlay, button.rect().center())
    finger.down((spot.x(), spot.y()))
    finger.move((spot.x() - 200, spot.y()))
    finger.up((spot.x() - 200, spot.y()))
    settle(qtbot)
    assert outcomes == []
    assert finger.labels() == ["Cancel", "More", "Capture"]


def test_more_lists_the_modifier_actions(
    finger: Finger, service: CaptureService, qtbot: QtBot
) -> None:
    """UX-TCH-05: every action the modifier keys reach has a button."""
    finger.drag((300, 200), (400, 300))
    finger.press("More")
    qtbot.waitUntil(lambda: "Back" in finger.labels())
    assert finger.labels() == [
        "Back",
        "Clipboard only",
        "File only",
        "Clipboard and file",
    ]
    finger.press("Back")
    qtbot.waitUntil(lambda: "Capture" in finger.labels())
    finger.press("More")
    qtbot.waitUntil(lambda: "Back" in finger.labels())
    with qtbot.waitSignal(service.captured) as signal:
        finger.press("Clipboard only")
    assert CaptureOf.signal(signal).output is ClickOutput.CLIPBOARD


def test_more_starts_a_scrolling_capture(
    finger: Finger, service: CaptureService, qtbot: QtBot
) -> None:
    """UX-TCH-05: scrolling is offered for a tapped window."""
    finger.tap((200, 200))
    finger.press("More")
    qtbot.waitUntil(lambda: "Back" in finger.labels())
    assert "Scroll: from here down" in finger.labels()
    with qtbot.waitSignal(service.scroll_requested) as signal:
        finger.press("Scroll: whole pane")
    assert signal.args == [Point(200, 200), "Dialog", True, ClickOutput.DEFAULT]
    assert service.by_touch


def moves(seen: Sequence[Spot]) -> list[Spot]:
    """Return the corners in turn; one step may paint more than once."""
    return [corner for corner, _ in groupby(seen)]


UR, UL, LL, LR = (1, -1), (-1, -1), (-1, 1), (1, 1)


def readout(monkeypatch: pytest.MonkeyPatch) -> list[Spot]:
    """Record the corner of the readout each time the overlay paints it."""
    seen: list[Spot] = []

    def record(
        home: Spot, box: Point, within: Rect, at: Point, moving: Sequence[Point]
    ) -> Point:
        spot = place_readout(home, box, within, at, moving)
        middle = within.center
        seen.append((-1 if spot.x < middle.x else 1, -1 if spot.y < middle.y else 1))
        return spot

    monkeypatch.setattr(overlay_module, "place_readout", record)
    return seen


def slide(finger: Finger, *path: Spot) -> None:
    """Move through ``path``, painting at every step."""
    for at in path:
        finger.move(at)
        finger.overlay.grab()


@pytest.mark.parametrize("magnifier", [True, False])
def test_readout_shows_in_the_upper_right_corner(
    finger: Finger,
    magnifier: bool,  # noqa: FBT001 - test case
) -> None:
    """UX-TCH-06: the point being placed shows away from the finger."""
    overlay = finger.overlay
    overlay._show_magnifier = magnifier
    finger.down((400, 400))
    finger.move((500, 480))
    image = overlay.grab().toImage()
    finger.move((505, 480))
    finger.up((505, 480))
    lifted = overlay.grab().toImage()
    at = (overlay.width() - 28, 28)
    assert image.pixelColor(*at) != lifted.pixelColor(*at)


@pytest.mark.parametrize("end", [(500, 500), (300, 500), (300, 300), (500, 300)])
def test_a_new_area_keeps_the_readout_in_the_upper_right(
    finger: Finger, monkeypatch: pytest.MonkeyPatch, end: Spot
) -> None:
    """UX-TCH-06: whichever way the first drag goes."""
    seen = readout(monkeypatch)
    finger.down((400, 400))
    slide(finger, end, (420, 380), (380, 420), end)
    assert set(seen) == {UR}
    finger.up(end)


@pytest.mark.parametrize(
    ("handle", "corner"),
    [
        ((250, 250), LR),
        ((550, 250), LL),
        ((550, 550), UL),
        ((250, 550), UR),
        ((250, 400), UR),
        ((400, 250), LL),
        ((550, 400), UL),
        ((400, 550), UR),
    ],
)
def test_readout_belongs_to_the_handle(
    finger: Finger, monkeypatch: pytest.MonkeyPatch, handle: Spot, corner: Spot
) -> None:
    """UX-TCH-06: opposite a corner; clear of both ends of an edge."""
    finger.drag((250, 250), (550, 550))
    seen = readout(monkeypatch)
    finger.down(handle)
    slide(finger, (handle[0] + 5, handle[1] - 5), (390, 390), (410, 410), handle)
    assert set(seen) == {corner}
    finger.up(handle)


def test_readout_steps_aside_and_returns(
    finger: Finger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UX-TCH-06: it is opposite only while the finger is near."""
    seen = readout(monkeypatch)
    finger.down((400, 400))
    slide(finger, (500, 300), (700, 100), (720, 80), (500, 300), (700, 100), (400, 300))
    assert moves(seen) == [UR, LL, UR, LL, UR]
    finger.up((400, 300))


def test_readout_never_covers_a_corner_that_moves(
    finger: Finger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UX-TCH-06: a corner carried under it by the finger moves it too."""
    seen = readout(monkeypatch)
    finger.down((400, 60))
    slide(finger, (500, 500), (720, 500), (500, 500))
    assert moves(seen) == [UR, LL, UR]
    finger.up((500, 500))
    seen.clear()
    finger.down((60, 60))
    slide(finger, (500, 500), (720, 720), (500, 500))
    assert moves(seen) == [UR, UL, UR]  # The lower left one is taken as well
    finger.up((500, 500))


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Escape])
def test_keyboard_still_works_after_a_touch(
    finger: Finger, outcomes: list[str], key: Qt.Key
) -> None:
    """UX-TCH-07: Enter confirms and Esc cancels a touch selection."""
    finger.drag((300, 200), (400, 300))
    QTest.keyClick(finger.overlay, Qt.Key.Key_Left)
    assert finger.area() == Rect(300, 200, 100, 100)
    QTest.keyClick(finger.overlay, key)
    assert outcomes == ["captured" if key is Qt.Key.Key_Return else "cancelled"]


def test_mouse_takes_over_after_a_touch(
    finger: Finger, service: CaptureService, qtbot: QtBot
) -> None:
    """UX-TCH-07: moving the mouse keeps the selection; pressing it starts over."""
    finger.drag((300, 200), (400, 300))
    QTest.mouseMove(finger.overlay, QPoint(30, 30))
    assert finger.area() == Rect(300, 200, 100, 100)
    with qtbot.waitSignal(service.captured) as signal:
        QTest.mouseClick(
            finger.overlay, Qt.MouseButton.LeftButton, pos=QPoint(200, 200)
        )
    assert CaptureOf.signal(signal).title == "Dialog"


def test_a_key_released_unseen_does_not_change_the_capture(
    finger: Finger, outcomes: list[str], qtbot: QtBot
) -> None:
    """UX-TCH-01: Ctrl from the hotkey does not turn Capture into scrolling."""
    finger.overlay.shared.set_modifiers(Qt.KeyboardModifier.ControlModifier)
    finger.tap((200, 200))
    finger.press("Capture")
    settle(qtbot)
    assert outcomes == ["captured"]


def test_buttons_work_with_the_mouse(
    finger: Finger, service: CaptureService, qtbot: QtBot
) -> None:
    """UX-TCH-07: the buttons take a mouse click too."""
    finger.tap((200, 200))
    with qtbot.waitSignal(service.captured):
        QTest.mouseClick(finger.button("Capture"), Qt.MouseButton.LeftButton)


@pytest.mark.parametrize(
    "bounds",
    [
        Rect(0, 0, 800, 800),
        Rect(0, 500, 300, 300),
        Rect(700, 0, 100, 60),
        Rect(100, 100, 50, 50),
    ],
)
def test_buttons_are_large_and_on_screen(
    finger: Finger, windows: FakeWindows, desktop: FakeDesktop, bounds: Rect
) -> None:
    """UX-TCH-04: buttons are at least 48 high and never off the monitor."""
    del windows, desktop
    finger.drag(
        (int(bounds.x), int(bounds.y)), (int(bounds.right) - 1, int(bounds.bottom) - 1)
    )
    bar = finger.overlay.action_bar
    assert finger.overlay.rect().contains(bar.geometry())
    assert all(b.height() >= 48 and b.width() >= 48 for b in bar.buttons)


@pytest.mark.parametrize(
    ("size", "end"),
    [((1600, 800), (700, 640)), ((700, 800), (600, 640)), ((800, 800), (700, 780))],
)
def test_more_stays_on_the_same_side(
    finger: Finger, qtbot: QtBot, size: Spot, end: Spot
) -> None:
    """UX-TCH-05: the longer list never jumps to the other side of the area."""
    finger.overlay.resize(*size)
    finger.drag((100, 300), end)
    bar = finger.overlay.action_bar
    area = finger.area()
    assert area is not None
    before = bar.geometry()
    below = before.top() > area.bottom
    finger.press("More")
    qtbot.waitUntil(lambda: "Back" in finger.labels())
    after = bar.geometry()
    assert finger.overlay.rect().contains(after)
    assert (after.center().y() > area.center.y) == below
    rows = {b.y() for b in bar.buttons}
    assert len(rows) < len(bar.buttons)
    if len(rows) == 1:
        assert after.y() == before.y()
    finger.press("Back")
    qtbot.waitUntil(lambda: "Capture" in finger.labels())
    assert bar.geometry() == before


def test_long_list_wraps_into_even_rows(finger: Finger, qtbot: QtBot) -> None:
    """UX-TCH-05: a list wider than the monitor uses as few rows as fit."""
    finger.overlay.resize(700, 400)
    finger.tap((200, 200))
    finger.press("More")
    qtbot.waitUntil(lambda: "Back" in finger.labels())
    bar = finger.overlay.action_bar
    assert finger.overlay.rect().contains(bar.geometry())
    assert 1 < len({b.y() for b in bar.buttons}) < len(bar.buttons)


def test_buttons_wrap_on_a_narrow_monitor(finger: Finger) -> None:
    """UX-TCH-04: every button stays on a 280 px wide (portrait, scaled) monitor."""
    finger.overlay.resize(280, 640)
    finger.tap((200, 200))
    bar = finger.overlay.action_bar
    assert finger.overlay.rect().contains(bar.geometry())
    assert all(bar.rect().contains(b.geometry()) for b in bar.buttons)


def test_lost_contact_keeps_the_selection(finger: Finger) -> None:
    """UX-TCH-03: when Windows takes the contact away, the last area returns."""
    finger.drag((300, 200), (400, 300))
    finger.down((500, 400))
    finger.move((600, 500))
    cancel = QTouchEvent(QEvent.Type.TouchCancel, finger._touchscreen)
    QApplication.sendEvent(finger.overlay, cancel)
    assert finger.area() == Rect(300, 200, 100, 100)
    assert finger.labels() == ["Cancel", "More", "Capture"]


def test_second_tap_and_enter_scroll_from_the_top(
    make_app: AppFactory, qtbot: QtBot
) -> None:
    """UX-TCH-08: tapping the marked point again, or Enter, means From top."""
    app = make_app()
    scrolling = app.controller._scrolling
    for confirm in ("tap", "enter"):
        helper = prepare(app)
        app.controller.capture_scrolling()
        qtbot.waitUntil(lambda: bool(scrolling.overlays))
        finger = Finger(qtbot, scrolling.overlays[0])
        finger.tap((30, 40))
        finger.overlay.grab()  # Paints the marker
        if confirm == "tap":
            finger.tap((32, 41))
        else:
            QTest.keyClick(finger.overlay, Qt.Key.Key_Return)
        start = helper.start
        assert isinstance(start, Mock)
        qtbot.waitUntil(lambda start=start: start.called)
        start.assert_called_once_with(Point(30, 40), from_top=True)
        helper.finished.emit(ScrollResult(None, "no", 0))


@pytest.mark.parametrize(
    ("button", "from_top"), [("From top", True), ("From here", False)]
)
def test_scrolling_chooser_by_touch(
    make_app: AppFactory,
    qtbot: QtBot,
    button: str,
    from_top: bool,  # noqa: FBT001 - test case
) -> None:
    """UX-TCH-08: tap a panel, choose where to start, stop and keep on screen."""
    app = make_app()
    helper = prepare(app)
    scrolling = app.controller._scrolling
    scrolling._stop_button_factory = lambda: StopButton(exclude=lambda _: True)
    app.controller.capture_scrolling()
    qtbot.waitUntil(lambda: bool(scrolling.overlays))
    finger = Finger(qtbot, scrolling.overlays[0])

    finger.drag((30, 40), (200, 200))  # A drag means nothing here
    assert finger.labels() == ["Cancel"]
    finger.tap((30, 40))
    settle(qtbot)
    assert finger.labels() == ["Cancel", "From here", "From top"]
    finger.press(button)

    qtbot.waitUntil(lambda: scrolling.stop_button is not None)
    assert isinstance(helper.start, Mock)
    assert isinstance(helper.stop, Mock)
    helper.start.assert_called_once_with(Point(30, 40), from_top=from_top)
    stop = scrolling.stop_button
    assert stop is not None
    assert not stop.geometry().contains(30, 40)
    stop.click()
    helper.stop.assert_called_once()
    assert scrolling.stop_button is None
    helper.finished.emit(ScrollResult(tall_image(), "", 2))
    qtbot.waitUntil(lambda: len(app.controller.workspace.documents) == 1)
    assert app.controller.editors[0].large_controls


def test_scrolling_from_the_mouse_has_no_stop_button(
    make_app: AppFactory, qtbot: QtBot
) -> None:
    """UX-TCH-08: mouse users see nothing new, and it never enters the image."""
    app = make_app()
    helper = prepare(app)
    scrolling = app.controller._scrolling
    start = helper.start
    assert isinstance(start, Mock)
    made: list[StopButton] = []

    def factory() -> StopButton:
        made.append(StopButton(exclude=lambda _: False))
        return made[-1]

    scrolling._stop_button_factory = factory
    scrolling.start_at(Point(5, 5), "")
    qtbot.waitUntil(lambda: start.called)
    assert made == []
    helper.finished.emit(ScrollResult(None, "no", 0))

    prepare(app)
    scrolling.start_at(Point(5, 5), "", by_touch=True)
    qtbot.waitUntil(lambda: bool(made))
    assert scrolling.stop_button is None


@pytest.mark.parametrize(
    ("size", "by_touch", "large"),
    [
        (TouchControls.AUTOMATIC, True, True),
        (TouchControls.AUTOMATIC, False, False),
        (TouchControls.ALWAYS, False, True),
        (TouchControls.NEVER, True, False),
    ],
)
def test_control_size_of_a_new_window(
    make_app: AppFactory,
    size: TouchControls,
    by_touch: bool,  # noqa: FBT001 - test case
    large: bool,  # noqa: FBT001 - test case
) -> None:
    """UX-TCH-14: the setting and the capture decide; a moved tab keeps it."""
    app = make_app()
    current = app.controller.settings
    app.controller.apply_settings(
        replace(current, editor=replace(current.editor, touch_controls=size))
    )
    app.controller.capture.captured.emit(
        Capture(
            tall_image(),
            CaptureMode.REGION,
            Rect(0, 0, 10, 10),
            "Shot",
            datetime.now().astimezone(),
            by_touch=by_touch,
        )
    )
    (editor,) = app.controller.editors
    assert editor.large_controls is large
    app.controller.workspace.move(editor, editor.pages[0])
    assert {e.large_controls for e in app.controller.editors} == {large}


def test_capture_says_whether_a_finger_made_it(
    finger: Finger, service: CaptureService, qtbot: QtBot
) -> None:
    """UX-TCH-14: a later capture without a finger is not a touch capture."""
    made: list[Capture] = []
    service.captured.connect(made.append)
    finger.drag((30, 40), (200, 200))
    finger.press("Capture")
    settle(qtbot)
    service.capture_fullscreen()
    qtbot.waitUntil(lambda: len(made) == 2)
    assert [c.by_touch for c in made] == [True, False]
