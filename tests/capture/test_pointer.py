"""Arrow-key pointer steps in physical pixels at fractional display scales."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QMouseEvent
from PySide6.QtTest import QTest
from pytestqt.qtbot import QtBot

from verdiclip.capture import overlay as overlay_api
from verdiclip.capture import pointer as pointer_api
from verdiclip.capture.grabber import FrozenScreen
from verdiclip.capture.models import ScreenGeometry
from verdiclip.capture.overlay import SelectionOverlay, SharedSelection
from verdiclip.capture.pointer import QtPointer, pixel_of, step, to_logical
from verdiclip.geometry import Point, Rect

# A 2880x1800 panel at 175%: Qt reports it as 1646x1029 logical pixels
X1 = ScreenGeometry("x1", Rect(0, 0, 1646, 1029), Rect(0, 0, 2880, 1800), 1.75)
# A 100% monitor to its right
SIDE = ScreenGeometry("side", Rect(2880, 0, 1920, 1080), Rect(2880, 0, 1920, 1080), 1.0)


class TestStep:
    """``step`` moves whole physical pixels and stops at the desktop's edge."""

    @pytest.mark.parametrize(
        ("delta", "expected"),
        [
            (Point(1, 0), Point(1069, 1628)),
            (Point(-1, 0), Point(1067, 1628)),
            (Point(0, 1), Point(1068, 1629)),
            (Point(0, -1), Point(1068, 1627)),
            (Point(10, 0), Point(1078, 1628)),
        ],
    )
    def test_each_press_moves_exactly_its_distance(
        self, delta: Point, expected: Point
    ) -> None:
        """Each press moves exactly its distance."""
        assert step(Point(1068, 1628), delta, [X1]) == expected

    def test_repeated_presses_visit_every_physical_pixel(self) -> None:
        """At 175% no pixel is skipped or repeated."""
        at = Point(1068, 1628)
        seen = []
        for _ in range(20):
            at = step(at, Point(1, 0), [X1])
            seen.append(int(at.x))
        assert seen == list(range(1069, 1089))

    @pytest.mark.parametrize(
        ("delta", "expected"),
        [
            (Point(1, 0), Point(2879, 1799)),
            (Point(0, 1), Point(2879, 1799)),
            (Point(10, 10), Point(2879, 1799)),
            (Point(-1, 0), Point(2878, 1799)),
        ],
    )
    def test_steps_past_the_bottom_right_corner_stay_on_it(
        self, delta: Point, expected: Point
    ) -> None:
        """Steps past the bottom right corner stay on it."""
        assert step(Point(2879, 1799), delta, [X1]) == expected

    def test_steps_past_the_top_left_corner_stay_on_it(self) -> None:
        """Steps past the top left corner stay on it."""
        assert step(Point(0, 0), Point(-1, -1), [X1]) == Point(0, 0)
        assert step(Point(3, 0), Point(-10, 0), [X1]) == Point(0, 0)

    def test_a_step_onto_the_next_monitor_crosses_over(self) -> None:
        """A step onto the next monitor crosses over."""
        assert step(Point(2879, 500), Point(1, 0), [X1, SIDE]) == Point(2880, 500)
        assert step(Point(2880, 500), Point(-1, 0), [X1, SIDE]) == Point(2879, 500)

    def test_a_step_into_a_gap_below_the_shorter_monitor_stops_at_its_edge(
        self,
    ) -> None:
        """The 1080-high side monitor ends above the X1's 1800 rows."""
        assert step(Point(3000, 1079), Point(0, 1), [X1, SIDE]) == Point(3000, 1079)

    def test_a_fractional_start_steps_from_its_pixel(self) -> None:
        """A position mapped back from logical pixels carries float error."""
        assert step(Point(1068.9999999, 1628.25), Point(1, 0), [X1]) == Point(
            1070, 1628
        )


class TestPixelOf:
    """Pixel of."""

    def test_float_error_snaps_to_the_intended_pixel(self) -> None:
        """Float error snaps to the intended pixel."""
        logical = 1069 / 1.75
        physical = X1.to_physical(Point(logical, 0))
        assert pixel_of(physical) == Point(1069, 0)

    def test_negative_positions_floor(self) -> None:
        """Negative positions floor."""
        assert pixel_of(Point(-0.5, -1.25)) == Point(-1, -2)


class TestToLogical:
    """To logical."""

    def test_maps_within_the_monitor(self) -> None:
        """Maps within the monitor."""
        assert to_logical(Point(1069, 1628), [X1]) == QPoint(610, 930)

    def test_the_last_physical_pixel_stays_on_the_monitor(self) -> None:
        """2879 / 1.75 is 1645.1; the logical edge (1646) belongs to no monitor."""
        assert to_logical(Point(2879, 1799), [X1]) == QPoint(1645, 1028)

    def test_off_desktop_pixels_clamp_to_the_nearest_monitor(self) -> None:
        """Off desktop pixels clamp to the nearest monitor."""
        assert to_logical(Point(2880, 1800), [X1]) == QPoint(1645, 1028)

    def test_qt_pointer_reports_no_native_position(self) -> None:
        """Qt pointer reports no native position."""
        assert QtPointer(lambda: [X1]).position() is None


@dataclass
class FakePointer:
    """A native pointer that records where it was moved."""

    at: Point | None
    moves: list[Point] = field(default_factory=list)

    def position(self) -> Point | None:
        """Return the recorded position."""
        return self.at

    def move(self, physical: Point) -> None:
        """Record the move."""
        self.moves.append(physical)
        if self.at is not None:  # A pointer that cannot be read stays unread
            self.at = physical


def _overlay(pointer: FakePointer, qtbot: QtBot) -> SelectionOverlay:
    desktop = QImage(2880, 1800, QImage.Format.Format_RGB32)
    desktop.fill(QColor(128, 128, 128))
    overlay = SelectionOverlay(
        X1,
        QGuiApplication.primaryScreen(),
        FrozenScreen(desktop, X1.physical),
        [],
        show_magnifier=True,
        shared=SharedSelection([X1]),
        pointer=pointer,
    )
    qtbot.addWidget(overlay)
    return overlay


def _move(global_pos: QPointF) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseMove,
        global_pos,
        global_pos,
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )


class TestArrowKeysAt175Percent:
    """UX-CAP-06 at a fractional scale, through the overlay's key handling."""

    def test_each_press_moves_the_pointer_and_the_loupe_one_pixel(
        self, qtbot: QtBot
    ) -> None:
        """Each press moves the pointer and the loupe one pixel."""
        pointer = FakePointer(Point(1068, 1628))
        overlay = _overlay(pointer, qtbot)

        QTest.keyClick(overlay, Qt.Key.Key_Right)
        assert pointer.moves == [Point(1069, 1628)]
        assert overlay.shared.pointer == Point(1069, 1628)

        QTest.keyClick(overlay, Qt.Key.Key_Right)
        QTest.keyClick(overlay, Qt.Key.Key_Down)
        QTest.keyClick(overlay, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
        assert pointer.moves[1:] == [
            Point(1070, 1628),
            Point(1070, 1629),
            Point(1060, 1629),
        ]
        assert overlay.shared.pointer == Point(1060, 1629)

    @pytest.mark.parametrize("key", [Qt.Key.Key_Right, Qt.Key.Key_Down])
    def test_pressing_past_the_corner_keeps_the_pointer_there(
        self, key: Qt.Key, qtbot: QtBot
    ) -> None:
        """Pressing past the corner keeps the pointer there."""
        pointer = FakePointer(Point(2879, 1799))
        overlay = _overlay(pointer, qtbot)

        QTest.keyClick(overlay, key)

        assert pointer.moves == [Point(2879, 1799)]
        assert overlay.shared.pointer == Point(2879, 1799)

    def test_without_a_native_position_it_steps_from_the_tracked_pointer(
        self, qtbot: QtBot
    ) -> None:
        """Without a native position it steps from the tracked pointer."""
        pointer = FakePointer(None)
        overlay = _overlay(pointer, qtbot)
        overlay.shared.move_to(Point(1068.9999999, 1628))

        QTest.keyClick(overlay, Qt.Key.Key_Right)

        assert pointer.moves == [Point(1070, 1628)]

    def test_with_no_position_known_it_reads_qt_first(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Before any mouse move, Qt's logical position seeds the first step."""
        monkeypatch.setattr(overlay_api.QCursor, "pos", lambda: QPoint(610, 930))
        pointer = FakePointer(None)
        overlay = _overlay(pointer, qtbot)

        QTest.keyClick(overlay, Qt.Key.Key_Up)

        assert pointer.moves == [Point(1067, 1626)]  # 610 * 1.75 = 1067.5

    def test_the_origin_is_a_real_position(self, qtbot: QtBot) -> None:
        """Pixel (0, 0) is not mistaken for an unknown position."""
        pointer = FakePointer(Point(0, 0))
        overlay = _overlay(pointer, qtbot)
        overlay.shared.move_to(Point(500, 500))

        QTest.keyClick(overlay, Qt.Key.Key_Right)

        assert pointer.moves == [Point(1, 0)]

    def test_sync_prefers_the_native_physical_position(self, qtbot: QtBot) -> None:
        """Sync prefers the native physical position."""
        pointer = FakePointer(Point(1069, 1628))
        overlay = _overlay(pointer, qtbot)

        overlay.sync_cursor()

        assert overlay.shared.pointer == Point(1069, 1628)

    def test_the_qt_echo_of_a_step_keeps_the_exact_pixel(self, qtbot: QtBot) -> None:
        """Qt's mouse move after a step maps back coarsely and is not taken."""
        pointer = FakePointer(None)
        overlay = _overlay(pointer, qtbot)
        overlay.shared.move_to(Point(1004, 900))

        QTest.keyClick(overlay, Qt.Key.Key_Right)
        logical = to_logical(Point(1005, 900), [X1])
        overlay.mouseMoveEvent(_move(QPointF(logical)))
        assert overlay.shared.pointer == Point(1005, 900)

        QTest.keyClick(overlay, Qt.Key.Key_Left)
        assert pointer.moves[-1] == Point(1004, 900)

        overlay.mouseMoveEvent(_move(QPointF(100, 100)))  # A real mouse move
        assert overlay.shared.pointer == Point(175, 175)

    def test_native_mouse_moves_use_the_native_pixel(self, qtbot: QtBot) -> None:
        """On Windows the pointer comes from the OS, not the coarse event."""
        pointer = FakePointer(Point(1069, 1628))
        overlay = _overlay(pointer, qtbot)

        overlay.mouseMoveEvent(_move(QPointF(610, 930)))

        assert overlay.shared.pointer == Point(1069, 1628)

    def test_a_native_position_off_every_monitor_is_ignored(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Native coordinates that match no monitor fall back to Qt's mapping."""
        monkeypatch.setattr(overlay_api.QCursor, "pos", lambda: QPoint(100, 100))
        pointer = FakePointer(Point(9999, 9999))
        overlay = _overlay(pointer, qtbot)

        overlay.sync_cursor()

        assert overlay.shared.pointer == Point(175, 175)

    def test_other_keys_do_not_move_the_pointer(self, qtbot: QtBot) -> None:
        """Other keys do not move the pointer."""
        pointer = FakePointer(Point(1068, 1628))
        overlay = _overlay(pointer, qtbot)

        QTest.keyClick(overlay, Qt.Key.Key_A)

        assert pointer.moves == []


class TestSystemPointer:
    """Which pointer the overlay drives."""

    def test_qt_pointer_moves_to_the_logical_pixel_on_the_monitor(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The Qt fallback never sends a position past the logical edge."""
        moved: list[QPoint] = []
        monkeypatch.setattr(pointer_api.QCursor, "setPos", moved.append)
        QtPointer(lambda: [X1]).move(Point(2879, 1799))
        QtPointer(list).move(Point(5, 5))  # No monitors: nothing to map to
        assert moved == [QPoint(1645, 1028)]

    def test_qt_offscreen_on_windows_is_the_qt_pointer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Tests on Qt's offscreen platform never drive the real mouse."""
        monkeypatch.setattr(pointer_api.sys, "platform", "win32")
        monkeypatch.setattr(
            pointer_api.QGuiApplication, "platformName", lambda: "offscreen"
        )
        assert isinstance(pointer_api.system_pointer(list), QtPointer)

    def test_off_windows_it_is_the_qt_pointer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only Windows has the native pointer API."""
        monkeypatch.setattr(pointer_api.sys, "platform", "linux")
        assert isinstance(pointer_api.system_pointer(list), QtPointer)

    def test_a_native_failure_falls_back_to_qt(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A missing user32 still leaves a working pointer."""

        def broken() -> pointer_api.Win32Pointer:
            raise OSError

        monkeypatch.setattr(pointer_api.sys, "platform", "win32")
        monkeypatch.setattr(
            pointer_api.QGuiApplication, "platformName", lambda: "windows"
        )
        monkeypatch.setattr(pointer_api, "Win32Pointer", broken)
        assert isinstance(pointer_api.system_pointer(list), QtPointer)

    @pytest.mark.skipif(sys.platform != "win32", reason="Win32 pointer")
    def test_win32_pointer_moves_in_physical_pixels(self) -> None:
        """The native pointer lands on the exact pixel it was sent to."""
        native = pointer_api.Win32Pointer()
        start = native.position()
        if start is None:
            pytest.skip("No interactive desktop to read the pointer from")
        try:
            native.move(Point(7, 9))
            assert native.position() == Point(7, 9)
        finally:
            native.move(start)
