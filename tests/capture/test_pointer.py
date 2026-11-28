"""Arrow-key pointer steps in physical pixels at fractional display scales."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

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

if TYPE_CHECKING:
    from _ctypes import _CArgObject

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

    def test_a_start_off_every_monitor_steps_onto_the_nearest(self) -> None:
        """A stale position off the desktop is pulled onto the closest monitor."""
        assert step(Point(4000, 1500), Point(1, 0), [X1, SIDE]) == Point(4001, 1079)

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
        # 611 * 1.75 = 1069.25 is nearer than 610 * 1.75 = 1067.5
        assert to_logical(Point(1069, 1628), [X1]) == QPoint(611, 930)

    def test_a_step_on_one_axis_never_moves_the_other(self) -> None:
        """Each axis picks its nearest logical pixel independently."""
        for x in range(60, 120):
            before = to_logical(Point(x, 89), [X1])
            after = to_logical(Point(x + 1, 89), [X1])
            assert after.y() == before.y() == 51  # 51 * 1.75 = 89.25
            assert after.x() >= before.x()
            assert abs(after.x() * 1.75 - (x + 1)) <= 1.75 / 2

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
    # Like Windows, keep the pointer on the real 2880x1800 panel
    desktop: Rect = field(default_factory=lambda: Rect(0, 0, 2880, 1800))

    def position(self) -> Point | None:
        """Return the recorded position."""
        return self.at

    def holds(self, physical: Point) -> bool:
        """Return True if still there (an unreadable pointer: until it left)."""
        return not self.left if self.at is None else self.at == physical

    refuse: bool = False
    left: bool = False  # An unreadable pointer the user has since moved

    def move(self, physical: Point) -> bool:
        """Record the move."""
        if self.refuse:
            return False
        self.moves.append(physical)
        if self.at is not None:  # A pointer that cannot be read stays unread
            self.at = Point(
                min(max(physical.x, self.desktop.left), self.desktop.right - 1),
                min(max(physical.y, self.desktop.top), self.desktop.bottom - 1),
            )
        return True


def _overlay(
    pointer: FakePointer,
    qtbot: QtBot,
    geometry: ScreenGeometry = X1,
    shared: SharedSelection | None = None,
) -> SelectionOverlay:
    desktop = QImage(4800, 1800, QImage.Format.Format_RGB32)  # X1 + SIDE
    desktop.fill(QColor(128, 128, 128))
    overlay = SelectionOverlay(
        geometry,
        QGuiApplication.primaryScreen(),
        # mss captures the real 1800-row desktop, whatever Qt's sizes say
        FrozenScreen(desktop, Rect(0, 0, 4800, 1800)),
        [],
        show_magnifier=True,
        shared=shared if shared is not None else SharedSelection([geometry]),
        pointer=pointer,
    )
    qtbot.addWidget(overlay)
    return overlay


def _mouse(kind: QEvent.Type, global_pos: QPointF) -> QMouseEvent:
    button = (
        Qt.MouseButton.NoButton
        if kind == QEvent.Type.MouseMove
        else Qt.MouseButton.LeftButton
    )
    return QMouseEvent(
        kind,
        global_pos,
        global_pos,
        button,
        button,
        Qt.KeyboardModifier.NoModifier,
    )


def _move(global_pos: QPointF) -> QMouseEvent:
    return _mouse(QEvent.Type.MouseMove, global_pos)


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

        assert pointer.at == Point(2879, 1799)
        assert overlay.shared.pointer == Point(2879, 1799)

    def test_the_real_last_row_holds_when_qt_rounds_the_monitor_taller(
        self, qtbot: QtBot
    ) -> None:
        """Qt's 1029 logical rows * 1.75 claim 1801 rows; Windows has 1800."""
        rounded = ScreenGeometry(
            "x1", Rect(0, 0, 1646, 1029), Rect(0, 0, 2880, 1801), 1.75
        )
        pointer = FakePointer(Point(1000, 1799))
        overlay = _overlay(pointer, qtbot, rounded)

        QTest.keyClick(overlay, Qt.Key.Key_Down)

        assert overlay.shared.pointer == Point(1000, 1799)

    def test_the_real_last_column_is_reachable_when_qt_rounds_it_away(
        self, qtbot: QtBot
    ) -> None:
        """A monitor rounded one column short still reaches the real last one."""
        short = ScreenGeometry(
            "x1", Rect(0, 0, 1645, 1029), Rect(0, 0, 2879, 1800), 1.75
        )
        pointer = FakePointer(Point(2878, 900))
        overlay = _overlay(pointer, qtbot, short)

        QTest.keyClick(overlay, Qt.Key.Key_Right)

        assert overlay.shared.pointer == Point(2879, 900)
        assert overlay.hovered_window() is None  # Still this monitor's pointer
        assert overlay._pointer_here() == Point(2879, 900)

    def test_a_click_after_a_step_acts_on_the_stepped_pixel(self, qtbot: QtBot) -> None:
        """The click's coarse logical position resolves to the exact pixel."""
        pointer = FakePointer(None)
        overlay = _overlay(pointer, qtbot)
        overlay.shared.move_to(Point(1004, 900))
        QTest.keyClick(overlay, Qt.Key.Key_Right)

        logical = QPointF(to_logical(Point(1005, 900), [X1]))
        overlay.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress, logical))

        assert overlay.shared.pressed
        assert overlay.shared.pointer == Point(1005, 900)

    def test_a_move_to_the_next_logical_pixel_is_not_an_echo(
        self, qtbot: QtBot
    ) -> None:
        """Once the cursor leaves the step's logical pixel, events are real."""
        pointer = FakePointer(None)
        overlay = _overlay(pointer, qtbot)
        overlay.shared.move_to(Point(1004, 900))
        QTest.keyClick(overlay, Qt.Key.Key_Right)  # Qt warps to logical 574

        pointer.left = True  # The user moves the mouse to logical 575
        overlay.mouseMoveEvent(_move(QPointF(575, 514)))

        assert overlay.shared.pointer == Point(1006.25, 899.5)

    def test_resync_from_qt_keeps_the_stepped_pixel(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Enter in the point chooser re-reads Qt's coarse position first."""
        overlay = _overlay(FakePointer(None), qtbot)
        overlay.shared.move_to(Point(1004, 900))
        QTest.keyClick(overlay, Qt.Key.Key_Right)
        warped = to_logical(Point(1005, 900), [X1])
        monkeypatch.setattr(overlay_api.QCursor, "pos", lambda: warped)

        overlay.sync_cursor()

        assert overlay.shared.pointer == Point(1005, 900)

    def test_rejected_native_coordinates_move_through_qt(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Native coordinates in another space are not sent a Qt-space target."""
        moved: list[QPoint] = []
        monkeypatch.setattr(pointer_api.QCursor, "setPos", moved.append)
        monkeypatch.setattr(pointer_api.QCursor, "pos", lambda: moved[-1])
        native = FakePointer(Point(9999, 9999))
        native.desktop = Rect(0, 0, 20000, 20000)
        overlay = _overlay(native, qtbot)
        overlay.shared.move_to(Point(1004, 900))

        QTest.keyClick(overlay, Qt.Key.Key_Right)

        assert native.moves == []
        assert moved == [to_logical(Point(1005, 900), [X1])]
        assert overlay.shared.pointer == Point(1005, 900)

    def test_the_echo_is_recognized_by_whichever_monitor_receives_it(
        self, qtbot: QtBot
    ) -> None:
        """Focus can stay on one overlay while the pointer is on another."""
        shared = SharedSelection([X1, SIDE])
        focused = _overlay(FakePointer(None), qtbot, SIDE, shared)
        under = _overlay(FakePointer(None), qtbot, X1, shared)
        shared.move_to(Point(1004, 900))

        QTest.keyClick(focused, Qt.Key.Key_Right)
        logical = QPointF(to_logical(Point(1005, 900), [X1]))
        under.mouseMoveEvent(_move(logical))

        assert shared.pointer == Point(1005, 900)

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

    def test_native_echo_and_later_moves(self, qtbot: QtBot) -> None:
        """Mouse moves use their own event positions, past the step's echo."""
        pointer = FakePointer(Point(1068, 1628))
        overlay = _overlay(pointer, qtbot)

        QTest.keyClick(overlay, Qt.Key.Key_Right)
        overlay.mouseMoveEvent(_move(QPointF(610, 930)))  # 1067.5: within reach
        assert overlay.shared.pointer == Point(1069, 1628)

        pointer.at = Point(2000, 100)  # The OS is already elsewhere
        overlay.mouseMoveEvent(_move(QPointF(600, 930)))
        assert overlay.shared.pointer == Point(1050, 1627.5)

    def test_a_native_position_off_every_monitor_is_ignored(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Native coordinates that match no monitor fall back to Qt's mapping."""
        monkeypatch.setattr(overlay_api.QCursor, "pos", lambda: QPoint(100, 100))
        pointer = FakePointer(Point(9999, 9999))
        overlay = _overlay(pointer, qtbot)

        overlay.sync_cursor()

        assert overlay.shared.pointer == Point(175, 175)

    def test_no_pointer_yet_means_no_pointer_here(self, qtbot: QtBot) -> None:
        """Before any position is known, no monitor claims the pointer."""
        overlay = _overlay(FakePointer(None), qtbot)
        assert overlay.hovered_window() is None

    def test_qt_echo_landing_on_the_rounded_pixel_is_kept(self) -> None:
        """Qt warps (76, 10) to logical (43, 6), landing on native (75, 11)."""
        on = {"step": True}
        shared = SharedSelection([X1])
        shared.warped(Point(76, 10), lambda: on["step"])
        assert shared.resolve(Point(75, 11)) == Point(76, 10)
        on["step"] = False  # Qt's cursor moved off logical (43, 6)
        assert shared.resolve(Point(77, 9)) == Point(77, 9)

    def test_native_return_to_the_previous_pixel_is_a_real_move(self) -> None:
        """While Windows says the pointer left the step, events are real."""
        at = {"x": 701}
        shared = SharedSelection([X1])
        shared.warped(Point(701, 700), lambda: Point(at["x"], 700) == Point(701, 700))
        assert shared.resolve(Point(700, 700)) == Point(701, 700)  # Coarse echo
        at["x"] = 700
        assert shared.resolve(Point(700, 700)) == Point(700, 700)

    def test_a_far_queued_event_is_real_even_with_the_pointer_back(self) -> None:
        """A click elsewhere, queued while the pointer returned, is not an echo."""
        shared = SharedSelection([X1])
        shared.warped(Point(701, 700), lambda: True)
        assert shared.resolve(Point(1500, 300)) == Point(1500, 300)
        assert shared.resolve(Point(700, 700)) == Point(701, 700)  # Then the echo

    @pytest.mark.parametrize("start", [Point(1068, 1628), None])
    def test_a_refused_move_leaves_the_selection(
        self, start: Point | None, qtbot: QtBot
    ) -> None:
        """If the pointer cannot move, the loupe does not pretend it did."""
        pointer = FakePointer(start, refuse=True)
        overlay = _overlay(pointer, qtbot)
        overlay.shared.move_to(Point(1068, 1628))

        QTest.keyClick(overlay, Qt.Key.Key_Right)

        assert overlay.shared.pointer == Point(1068, 1628)

    def test_the_real_last_column_belongs_to_its_monitor_for_capture(self) -> None:
        """Clicks there pick that monitor, as painting does."""
        short = ScreenGeometry(
            "x1", Rect(0, 0, 1645, 1029), Rect(0, 0, 2879, 1800), 1.75
        )
        shared = SharedSelection([short, SIDE])
        assert shared.screen_at(Point(2879, 900)) is short
        assert shared.screen_at(Point(2880, 900)) is SIDE
        assert shared.screen_at(Point(2885, 1500)) is None

    def test_late_qt_echoes_of_a_quick_run_keep_the_latest_step(self) -> None:
        """Three quick Right presses: earlier echoes arrive after later steps."""
        on = {"step": True}
        shared = SharedSelection([X1])
        echoes = []
        for x in (176, 177, 178):
            shared.warped(Point(x, 500), lambda: on["step"])
            logical = to_logical(Point(x, 500), [X1])
            echoes.append(shared.to_physical(Point(logical.x(), logical.y())))
        for echo in echoes:
            assert shared.resolve(echo) == Point(178, 500)
        on["step"] = False  # The user moves the mouse
        assert shared.resolve(Point(300, 500)) == Point(300, 500)
        on["step"] = True
        assert shared.resolve(echoes[-1]) == echoes[-1]  # The run has ended

    def test_late_native_echoes_of_a_quick_run_keep_the_latest_step(self) -> None:
        """Natively, earlier steps' echoes resolve while the pointer is on the last."""
        shared = SharedSelection([X1])
        for x in (176, 177, 178):
            shared.warped(Point(x, 500), lambda: True)
        assert shared.resolve(Point(175.25, 500)) == Point(178, 500)
        assert shared.resolve(Point(176, 500)) == Point(178, 500)

    def test_a_real_move_back_to_an_earlier_step_is_taken(self) -> None:
        """Natively, history counts only while the pointer is on the last step."""
        at = {"x": 12}
        shared = SharedSelection([X1])
        shared.warped(Point(11, 500), lambda: at["x"] == 12)
        shared.warped(Point(12, 500), lambda: at["x"] == 12)
        at["x"] = 11
        assert shared.resolve(Point(11, 500)) == Point(11, 500)

    def test_qt_steps_stop_at_the_captured_desktop(self, qtbot: QtBot) -> None:
        """Qt's 1801-row guess never moves the loupe onto a row not captured."""
        rounded = ScreenGeometry(
            "x1", Rect(0, 0, 1646, 1029), Rect(0, 0, 2880, 1801), 1.75
        )
        overlay = _overlay(FakePointer(None), qtbot, rounded)
        overlay.shared.move_to(Point(1000, 1799))  # The frozen desktop: 1800 rows

        QTest.keyClick(overlay, Qt.Key.Key_Down)

        assert overlay.shared.pointer == Point(1000, 1799)

    def test_a_warp_without_monitors_echoes_itself(self) -> None:
        """With no monitors to map through, only the pixel itself matches."""
        on = {"step": True}
        shared = SharedSelection()
        shared.warped(Point(5, 5), lambda: on["step"])
        assert shared.resolve(Point(5.5, 5.2)) == Point(5, 5)
        on["step"] = False
        assert shared.resolve(Point(9, 9)) == Point(9, 9)

    def test_a_queued_click_at_an_earlier_step_keeps_its_pixel(self) -> None:
        """Clicks resolve only against the latest step, moves against all."""
        shared = SharedSelection([X1])
        shared.warped(Point(110, 500), lambda: True)
        shared.warped(Point(120, 500), lambda: True)
        assert shared.resolve(Point(110, 500), history=False) == Point(110, 500)
        assert shared.resolve(Point(120, 500), history=False) == Point(120, 500)
        assert shared.resolve(Point(110, 500)) == Point(120, 500)

    def test_a_real_qt_move_back_to_an_earlier_step_is_taken(self) -> None:
        """Through Qt too, history ends once the cursor leaves the latest step."""
        on = {"step": True}
        shared = SharedSelection([X1])
        shared.warped(Point(101, 500), lambda: on["step"])
        shared.warped(Point(102, 500), lambda: on["step"])
        on["step"] = False
        assert shared.resolve(Point(101, 500)) == Point(101, 500)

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
        monkeypatch.setattr(pointer_api.QCursor, "pos", lambda: moved[-1])
        QtPointer(lambda: [X1]).move(Point(2879, 1799))
        assert not QtPointer(list).move(Point(5, 5))  # No monitors to map to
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

    def test_a_dpi_virtualized_thread_gets_the_qt_pointer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without per-monitor awareness, native coordinates are not Qt's."""
        monkeypatch.setattr(pointer_api.sys, "platform", "win32")
        monkeypatch.setattr(
            pointer_api.QGuiApplication, "platformName", lambda: "windows"
        )
        monkeypatch.setattr(pointer_api, "per_monitor_dpi_aware", lambda: False)
        assert isinstance(pointer_api.system_pointer(list), QtPointer)

    def test_qt_pointer_holds_while_on_the_logical_pixel(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Qt's cursor holds a pixel while on the logical pixel mapped to it."""
        here = {"pos": to_logical(Point(1005, 900), [X1])}
        monkeypatch.setattr(pointer_api.QCursor, "pos", lambda: here["pos"])
        qt = QtPointer(lambda: [X1])
        assert qt.holds(Point(1005, 900))
        here["pos"] = QPoint(575, 514)
        assert not qt.holds(Point(1005, 900))
        assert not QtPointer(list).holds(Point(1005, 900))

    def test_a_refused_qt_warp_reports_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """If the cursor is not where Qt was asked to put it, the move failed."""
        monkeypatch.setattr(pointer_api.QCursor, "setPos", lambda _p: None)
        monkeypatch.setattr(pointer_api.QCursor, "pos", lambda: QPoint(1, 1))
        assert not QtPointer(lambda: [X1]).move(Point(1005, 900))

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
        monkeypatch.setattr(pointer_api, "per_monitor_dpi_aware", lambda: True)
        monkeypatch.setattr(pointer_api, "Win32Pointer", broken)
        assert isinstance(pointer_api.system_pointer(list), QtPointer)

    def test_win32_pointer_calls_the_cursor_api(self) -> None:
        """GetPhysicalCursorPos fills a POINT; the setter gets whole pixels."""
        result = {"ok": True}
        sent: list[tuple[int, int]] = []

        def get_cursor_pos(ref: _CArgObject) -> int:
            point = ctypes.cast(ref, ctypes.POINTER(ctypes.wintypes.POINT)).contents
            point.x, point.y = 1069, 1628
            return int(result["ok"])

        def set_cursor_pos(x: int, y: int) -> int:
            sent.append((x, y))
            return 1

        native = pointer_api.Win32Pointer(get_cursor_pos, set_cursor_pos)
        assert native.position() == Point(1069, 1628)
        assert native.move(Point(1070.0, 1628.0))
        assert sent == [(1070, 1628)]
        assert native.holds(Point(1069, 1628))
        assert not native.holds(Point(1070, 1628))
        result["ok"] = False
        assert native.position() is None

    @pytest.mark.skipif(sys.platform != "win32", reason="Win32 pointer")
    def test_win32_pointer_binds_user32(self) -> None:
        """The real binding loads and reads without moving the pointer."""
        position = pointer_api.Win32Pointer().position()
        assert position is None or isinstance(position, Point)

    @pytest.mark.native_desktop
    @pytest.mark.skipif(sys.platform != "win32", reason="Win32 pointer")
    def test_win32_pointer_moves_in_physical_pixels(self, qapp: object) -> None:
        """The native pointer lands on the exact pixel it was sent to."""
        del qapp  # The platform is known only once Qt is up
        if QGuiApplication.platformName() != "windows":
            pytest.skip("Needs Qt's native Windows platform, not offscreen")
        native = pointer_api.Win32Pointer()
        start = native.position()
        if start is None:
            pytest.skip("No interactive desktop to read the pointer from")
        try:
            native.move(Point(7, 9))
            assert native.position() == Point(7, 9)
        finally:
            native.move(start)
