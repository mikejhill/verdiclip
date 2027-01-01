"""Capture journeys: the frozen overlay, window picking, and repeat."""

from __future__ import annotations

import gc
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot
from pytestqt.wait_signal import SignalBlocker
from tests.ux.conftest import Stopwatch

from verdiclip.capture.gestures import (
    ClickAction,
    ClickGestures,
    ClickOutput,
    ClickTarget,
)
from verdiclip.capture.grabber import FrozenScreen
from verdiclip.capture.models import Capture, CaptureMode, ScreenGeometry
from verdiclip.capture.overlay import SelectionOverlay, SharedSelection
from verdiclip.capture.scroll_selection import PointOverlay
from verdiclip.capture.service import CaptureService
from verdiclip.exceptions import CaptureError
from verdiclip.geometry import Point, Rect

pytestmark = pytest.mark.ux


@dataclass(frozen=True, slots=True)
class FakeWindow:
    """A window on the fake desktop."""

    title: str
    bounds: Rect
    handle: int = 0


@dataclass(slots=True)
class FakeDesktop:
    """A desktop whose pixels change every time it is frozen."""

    frames: int = 0
    fail: bool = False

    def freeze(self) -> FrozenScreen:
        """Return a desktop image covering every Qt screen, tinted per frame."""
        if self.fail:
            msg = "screen is locked"
            raise CaptureError(msg)
        self.frames += 1
        geo = QGuiApplication.primaryScreen().virtualGeometry()
        image = QImage(geo.width(), geo.height(), QImage.Format.Format_RGB32)
        image.fill(QColor(10 * self.frames, 100, 200))
        painter = QPainter(image)
        painter.fillRect(100, 100, 50, 50, QColor("black"))
        painter.end()
        return FrozenScreen(
            image=image, bounds=Rect(geo.x(), geo.y(), geo.width(), geo.height())
        )


@dataclass(frozen=True, slots=True)
class WideDesktop:
    """The Qt screen plus a monitor ``extra`` that Qt doesn't know about."""

    extra: Rect

    def freeze(self) -> FrozenScreen:
        """Return a desktop image covering the Qt screen and ``extra``."""
        geo = QGuiApplication.primaryScreen().virtualGeometry()
        bounds = Rect(geo.x(), geo.y(), geo.width(), geo.height()).united(self.extra)
        image = QImage(
            int(bounds.width), int(bounds.height), QImage.Format.Format_RGB32
        )
        image.fill(QColor("gray"))
        return FrozenScreen(image=image, bounds=bounds)


@dataclass(slots=True)
class FakeWindows:
    """Windows on the fake desktop, topmost first."""

    windows: list[FakeWindow] = field(default_factory=list)
    active: FakeWindow | None = None

    def visible_windows(
        self, *, exclude: frozenset[int] = frozenset()
    ) -> Sequence[FakeWindow]:
        """Return the windows."""
        return [w for w in self.windows if w.handle not in exclude]

    def foreground(self) -> FakeWindow | None:
        """Return the active window."""
        return self.active


@pytest.fixture
def desktop() -> FakeDesktop:
    """The fake desktop."""
    return FakeDesktop()


@pytest.fixture
def windows() -> FakeWindows:
    """Two overlapping windows; the small one is on top."""
    small = FakeWindow("Dialog", Rect(120, 120, 200, 150), 2)
    big = FakeWindow("Editor", Rect(50, 50, 600, 400), 1)
    return FakeWindows([small, big], active=big)


@pytest.fixture
def service(
    qtbot: QtBot, desktop: FakeDesktop, windows: FakeWindows
) -> Iterator[CaptureService]:
    """A capture service over the fakes."""
    del qtbot
    created = CaptureService(desktop, windows)
    yield created
    created.cancel()


class CaptureOf:
    """Typed access to captures carried by signals."""

    @staticmethod
    def signal(blocker: SignalBlocker) -> Capture:
        """Return the Capture emitted to ``blocker``."""
        args = blocker.args or []
        value = args[0]
        assert isinstance(value, Capture)
        return value


class Overlay:
    """Drive the overlay like a mouse and keyboard would."""

    def __init__(self, service: CaptureService) -> None:
        QApplication.processEvents()  # Deliver the queued capture request.
        self._overlay: SelectionOverlay = service.overlays[0]

    @property
    def widget(self) -> SelectionOverlay:
        """Return the overlay widget."""
        return self._overlay

    def drag(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        """Drag from ``start`` to ``end`` (overlay pixels)."""
        QTest.mousePress(
            self._overlay,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            QPoint(*start),
        )
        for i in range(1, 5):
            x = start[0] + (end[0] - start[0]) * i // 4
            y = start[1] + (end[1] - start[1]) * i // 4
            QTest.mouseMove(self._overlay, QPoint(x, y))
        QTest.mouseRelease(
            self._overlay,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            QPoint(*end),
        )

    def hover(self, at: tuple[int, int]) -> None:
        """Move the pointer without pressing.

        Qt drops a move to where the last test event left the pointer, so
        step beside ``at`` first; otherwise the overlay never sees the move.
        """
        QTest.mouseMove(self._overlay, QPoint(at[0] + 1, at[1] + 1))
        QTest.mouseMove(self._overlay, QPoint(*at))

    def click(
        self,
        at: tuple[int, int],
        button: Qt.MouseButton = Qt.MouseButton.LeftButton,
        modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        """Click at ``at``."""
        QTest.mouseMove(self._overlay, QPoint(*at))
        QTest.mouseClick(self._overlay, button, modifier, QPoint(*at))


class TestRegionCapture:
    """The region overlay."""

    def test_overlay_appears_frozen_within_budget(
        self, service: CaptureService, desktop: FakeDesktop, qtbot: QtBot
    ) -> None:
        """Every monitor gets a frozen overlay quickly; content changes don't affect it.

        UX-CAP-01. Like the other budgets, this is per capture: the first overlay
        in a process loads Qt's fonts (seconds on Windows), and a running
        VerdiClip has already paid for that.
        """
        service.capture_region()
        qtbot.waitUntil(lambda: bool(service.overlays))
        service.overlays[0].grab()
        service.cancel()
        desktop.frames = 0
        gc.collect()
        clock = Stopwatch()

        service.capture_region()
        qtbot.waitUntil(lambda: bool(service.overlays))

        overlays = service.overlays
        assert len(overlays) == len(QGuiApplication.screens())
        assert all(o.isVisible() for o in overlays)
        assert clock.elapsed_ms < 150
        assert desktop.frames == 1
        qtbot.wait(20)
        assert desktop.frames == 1

    def test_guides_and_highlight_appear_without_moving_the_mouse(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """Pressing the hotkey with the mouse resting shows guides and highlight.

        UX-CAP-01, UX-CAP-04.
        """
        QCursor.setPos(QPoint(200, 200))

        service.capture_region()
        qtbot.waitUntil(lambda: bool(service.overlays))

        overlay = service.overlays[0]
        hovered = overlay.hovered_window()
        assert hovered is not None
        assert hovered.title == "Dialog"
        shown = overlay.grab().toImage()
        idle = QColor(shown.pixelColor(200, 20))  # On the vertical guide line
        beside = QColor(shown.pixelColor(260, 20))  # Same row, off the guides
        assert idle != beside, "the vertical guide line should be drawn already"

    def test_drag_captures_exact_frozen_pixels(
        self, service: CaptureService, desktop: FakeDesktop, qtbot: QtBot
    ) -> None:
        """The dragged rectangle's frozen pixels are captured at full resolution.

        UX-CAP-02, UX-CAP-03.
        """
        service.capture_region()
        overlay = Overlay(service)
        desktop.frames = 50  # Anything frozen later would look different

        with qtbot.waitSignal(service.captured) as signal:
            overlay.drag((90, 90), (160, 140))

        capture = CaptureOf.signal(signal)
        assert capture.mode is CaptureMode.REGION
        assert (capture.image.width(), capture.image.height()) == (71, 51)
        assert capture.image.pixelColor(20, 20) == QColor("black")
        assert capture.image.pixelColor(2, 2) == QColor(10, 100, 200)
        assert not service.is_selecting

    @pytest.mark.parametrize("backwards", [False, True])
    def test_drag_from_corner_to_corner_keeps_every_border(
        self, desktop: FakeDesktop, qtbot: QtBot, *, backwards: bool
    ) -> None:
        """UX-CAP-03: the pixels under both ends of the drag are captured."""
        border, inside = QColor(170, 180, 250), QColor(33, 35, 46)
        image = desktop.freeze().image
        painter = QPainter(image)
        painter.fillRect(40, 50, 80, 30, border)
        painter.fillRect(41, 51, 78, 28, inside)
        painter.end()
        bounds = Rect(0, 0, image.width(), image.height())
        screen = ScreenGeometry("only", bounds, bounds, 1.0)
        overlay = SelectionOverlay(
            screen,
            QGuiApplication.primaryScreen(),
            FrozenScreen(image, bounds),
            [],
            show_magnifier=False,
        )
        qtbot.addWidget(overlay)
        overlay.show()
        corners = [QPoint(40, 50), QPoint(119, 79)]
        if backwards:
            corners.reverse()
        left, no_mods = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier

        with qtbot.waitSignal(overlay.region_chosen) as signal:
            QTest.mousePress(overlay, left, no_mods, corners[0])
            QTest.mouseMove(overlay, corners[1])
            QTest.mouseRelease(overlay, left, no_mods, corners[1])

        assert signal.args is not None
        shot = FrozenScreen(image, bounds).crop(signal.args[0])
        assert (shot.width(), shot.height()) == (80, 30)
        assert shot.pixelColor(0, 15) == shot.pixelColor(79, 15) == border
        assert shot.pixelColor(40, 0) == shot.pixelColor(40, 29) == border

    def test_drag_past_the_desktop_stops_at_its_last_pixel(
        self, two_monitors: TwoMonitors
    ) -> None:
        """UX-CAP-03: the area reaches the desktop's edge and not beyond it."""
        right, left = two_monitors.right, Qt.MouseButton.LeftButton
        no_mods = Qt.KeyboardModifier.NoModifier
        QTest.mousePress(right, left, no_mods, QPoint(300, 200))
        QTest.mouseMove(right, QPoint(450, 350))
        QTest.mouseRelease(right, left, no_mods, QPoint(450, 350))

        assert two_monitors.regions == [Rect(700, 200, 100, 100)]

    @pytest.mark.parametrize(
        ("start", "end"),
        [
            ((200, 200), (260, 202)),
            ((200, 200), (202, 260)),
            ((399, 100), (450, 150)),  # Out from the desktop's last column
        ],
    )
    def test_drag_under_3_px_in_one_direction_captures_nothing(
        self, two_monitors: TwoMonitors, start: tuple[int, int], end: tuple[int, int]
    ) -> None:
        """UX-CAP-03: a sliver is not a region."""
        overlay, left = two_monitors.right, Qt.MouseButton.LeftButton
        no_mods = Qt.KeyboardModifier.NoModifier
        QTest.mousePress(overlay, left, no_mods, QPoint(*start))
        QTest.mouseMove(overlay, QPoint(*end))
        QTest.mouseRelease(overlay, left, no_mods, QPoint(*end))

        assert two_monitors.regions == []

    def test_dimension_label_shows_while_dragging(
        self, service: CaptureService
    ) -> None:
        """UX-CAP-02: the selection is reported in physical pixels while dragging."""
        service.capture_region()
        overlay = Overlay(service)
        QTest.mousePress(
            overlay.widget,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            QPoint(10, 10),
        )
        QTest.mouseMove(overlay.widget, QPoint(110, 60))

        selection = overlay.widget.selection()

        assert selection == Rect(10, 10, 101, 51)

    @pytest.mark.parametrize("cancel", ["escape", "right_click"])
    def test_escape_or_right_click_cancels(
        self, service: CaptureService, qtbot: QtBot, cancel: str
    ) -> None:
        """UX-CAP-05: Esc or right-click closes the overlay without capturing."""
        service.capture_region()
        overlay = Overlay(service)
        captured: list[object] = []
        service.captured.connect(captured.append)

        with qtbot.waitSignal(service.cancelled):
            if cancel == "escape":
                QTest.keyClick(overlay.widget, Qt.Key.Key_Escape)
            else:
                overlay.click((50, 50), Qt.MouseButton.RightButton)

        assert not service.is_selecting
        assert captured == []

    def test_jittery_click_is_a_click_not_a_tiny_region(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """Moving under 3 px counts as a click on what is beneath.

        UX-CAP-03, UX-CAP-04.
        """
        service.capture_region()
        overlay = Overlay(service)
        overlay.hover((200, 200))

        with qtbot.waitSignal(service.captured) as signal:
            overlay.drag((200, 200), (202, 201))

        capture = CaptureOf.signal(signal)
        assert capture.mode is CaptureMode.WINDOW
        assert capture.image.width() > 3

    def test_enter_starts_and_finishes_a_selection(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """UX-CAP-15: Enter presses at the cursor, and Enter again releases."""
        service.capture_region()
        overlay = Overlay(service)
        overlay.hover((90, 90))
        QTest.keyClick(overlay.widget, Qt.Key.Key_Return)
        overlay.hover((160, 140))

        assert overlay.widget.selection() == Rect(90, 90, 71, 51)
        with qtbot.waitSignal(service.captured) as signal:
            QTest.keyClick(overlay.widget, Qt.Key.Key_Enter)

        capture = CaptureOf.signal(signal)
        assert capture.mode is CaptureMode.REGION
        assert (capture.image.width(), capture.image.height()) == (71, 51)

    def test_enter_twice_without_moving_captures_window(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """UX-CAP-15: like a click, Enter-Enter in place picks the window beneath."""
        service.capture_region()
        overlay = Overlay(service)
        overlay.hover((200, 200))
        QTest.keyClick(overlay.widget, Qt.Key.Key_Return)

        with qtbot.waitSignal(service.captured) as signal:
            QTest.keyClick(overlay.widget, Qt.Key.Key_Return)

        capture = CaptureOf.signal(signal)
        assert capture.mode is CaptureMode.WINDOW
        assert capture.title == "Dialog"

    def test_click_finishes_a_selection_started_with_enter(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """UX-CAP-15: a click ends an Enter selection there, like a mouse release."""
        service.capture_region()
        overlay = Overlay(service)
        overlay.hover((90, 90))
        QTest.keyClick(overlay.widget, Qt.Key.Key_Return)
        overlay.hover((160, 140))

        with qtbot.waitSignal(service.captured) as signal:
            overlay.click((160, 140))

        capture = CaptureOf.signal(signal)
        assert capture.mode is CaptureMode.REGION
        assert (capture.image.width(), capture.image.height()) == (71, 51)


class TestMagnifier:
    """The loupe that follows the cursor."""

    def test_reticle_is_one_image_pixel_wide_around_the_cursor_pixel(self) -> None:
        """UX-CAP-06: bands one zoomed pixel wide frame the unobscured cursor pixel."""
        desktop = QImage(800, 600, QImage.Format.Format_RGB32)
        desktop.fill(QColor(128, 128, 128))
        desktop.setPixelColor(100, 100, QColor("white"))
        bounds = Rect(0, 0, 800, 600)
        overlay = SelectionOverlay(
            ScreenGeometry("only", bounds, bounds, 1.0),
            QGuiApplication.primaryScreen(),
            FrozenScreen(desktop, bounds),
            [],
            show_magnifier=True,
        )
        overlay.show()
        # QTest's cached window position can suppress a same-coordinate move
        # after another journey. Approach the sampled pixel from a distinct point.
        QTest.mouseMove(overlay, QPoint(90, 90))
        QTest.mouseMove(overlay, QPoint(100, 100))

        shown = overlay.grab().toImage()
        overlay.close()

        # Loupe at cursor + 24; the cursor pixel is cell 15 of 31, 4 px per cell
        cell = 124 + 15 * 4
        gray = QColor(128, 128, 128)

        def reddish(x: int, y: int) -> bool:
            color = shown.pixelColor(x, y)
            return color.red() > 150 and color.green() < 100

        for dx in range(4):
            for dy in range(4):
                assert shown.pixelColor(cell + dx, cell + dy) == QColor("white")
        assert reddish(cell - 1, cell + 1)  # Outline just outside the cell
        assert shown.pixelColor(cell - 3, cell + 1) == gray  # Gap before the band
        for offset in range(4):  # Bands are exactly one cell thick
            assert reddish(130, cell + offset)
            assert reddish(cell + offset, 130)
        assert shown.pixelColor(130, cell - 1) == gray
        assert shown.pixelColor(130, cell + 4) == gray
        assert shown.pixelColor(cell - 1, 130) == gray
        assert shown.pixelColor(cell + 4, 130) == gray

    @pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 3.0])
    def test_guides_and_reticle_keep_their_shape_as_the_cursor_steps(
        self, scale: float
    ) -> None:
        """UX-CAP-06: at any scale, every cursor pixel draws the same picture."""
        gray = QColor(128, 128, 128)
        physical = Rect(0, 0, 1200, 900)
        desktop = QImage(1200, 900, QImage.Format.Format_RGB32)
        desktop.fill(gray)
        logical = Rect(0, 0, round(1200 / scale), round(900 / scale))
        overlay = SelectionOverlay(
            ScreenGeometry("only", logical, physical, scale),
            QGuiApplication.primaryScreen(),
            FrozenScreen(desktop, physical),
            [],
            show_magnifier=True,
        )
        zoom = round(4 * scale)
        loupes = []
        for step in range(8):
            x, y = 301 + step, 203 + step
            overlay.shared.move_to(Point(x, y))
            shown = QImage(1200, 900, QImage.Format.Format_RGB32)
            shown.setDevicePixelRatio(scale)
            overlay.render(shown)

            dimmed = shown.pixelColor(20, 20)
            columns = {
                i
                for i in range(x - 9, x + 10)
                for j in range(20, 60)
                if shown.pixelColor(i, j) != dimmed
            }
            rows = {
                j
                for j in range(y - 9, y + 10)
                for i in range(20, 60)
                if shown.pixelColor(i, j) != dimmed
            }
            assert (columns, rows) == ({x}, {y})

            # Inside the white frame, above the coordinates
            inset = round(6 * scale)
            side = 31 * zoom - 2 * inset
            corner = round(24 * scale) + inset
            loupe = shown.copy(x + corner, y + corner, side, side)
            assert loupe == loupe.flipped(
                Qt.Orientation.Horizontal | Qt.Orientation.Vertical
            )
            middle = side // 2
            across = [loupe.pixelColor(middle, j) == gray for j in range(side)]
            clear = across[middle - zoom // 2 : middle - zoom // 2 + zoom]
            assert clear == [True] * zoom  # The cursor pixel is not covered
            loupes.append(loupe)
        overlay.close()

        assert all(loupe == loupes[0] for loupe in loupes)


class TestWindowPicking:
    """Clicking windows on the overlay."""

    def test_hover_highlights_topmost_and_click_captures_it(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """Hovering highlights the topmost window; a click captures exactly its bounds.

        UX-CAP-04.
        """
        service.capture_region()
        overlay = Overlay(service)
        overlay.hover((200, 200))
        hovered = overlay.widget.hovered_window()

        with qtbot.waitSignal(service.captured) as signal:
            overlay.click((200, 200))

        assert hovered is not None
        assert hovered.title == "Dialog"
        capture = CaptureOf.signal(signal)
        assert capture.mode is CaptureMode.WINDOW
        assert capture.title == "Dialog"
        assert (capture.image.width(), capture.image.height()) == (200, 150)

    def test_click_on_desktop_captures_monitor(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """UX-CAP-04: clicking where no window is captures that whole monitor."""
        service.capture_region()
        overlay = Overlay(service)
        screen = QGuiApplication.primaryScreen().geometry()

        with qtbot.waitSignal(service.captured) as signal:
            overlay.click((screen.width() - 5, screen.height() - 5))

        capture = CaptureOf.signal(signal)
        assert (capture.image.width(), capture.image.height()) == (
            screen.width(),
            screen.height(),
        )

    def test_ctrl_click_asks_for_a_scrolling_capture(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """Ctrl+click hands the point and window title over and captures nothing."""
        service.capture_region()
        overlay = Overlay(service)
        captured: list[object] = []
        service.captured.connect(captured.append)

        with qtbot.waitSignal(service.scroll_requested) as signal:
            overlay.click((200, 200), modifier=Qt.KeyboardModifier.ControlModifier)

        point, title, from_top, output = signal.args or [None, None, None, None]
        assert isinstance(point, Point)
        assert title == "Dialog"
        assert from_top is False  # Ctrl alone: from the current position
        assert output is ClickOutput.DEFAULT
        assert not service.overlays
        assert not captured

    def test_ctrl_alt_click_asks_for_a_capture_from_the_top(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """Ctrl+Alt+click asks for the whole panel, top to bottom."""
        service.capture_region()
        overlay = Overlay(service)
        with qtbot.waitSignal(service.scroll_requested) as signal:
            overlay.click(
                (200, 200),
                modifier=Qt.KeyboardModifier.ControlModifier
                | Qt.KeyboardModifier.AltModifier,
            )
        assert (signal.args or [None, None, None])[2] is True


class TestUniversalModifiers:
    """Modifiers held as a click or drag ends choose the configured action."""

    def test_alt_click_captures_the_window_for_the_clipboard_only(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """Alt+click (default): the window, marked to be copied and nothing else."""
        service.capture_region()
        overlay = Overlay(service)
        with qtbot.waitSignal(service.captured) as signal:
            overlay.click((200, 200), modifier=Qt.KeyboardModifier.AltModifier)
        capture = CaptureOf.signal(signal)
        assert capture.mode is CaptureMode.WINDOW
        assert capture.output is ClickOutput.CLIPBOARD

    def test_a_drag_ended_with_shift_keeps_its_region_and_saves(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """A drag ignores the click target but takes the output (Shift: save)."""
        service.capture_region()
        overlay = Overlay(service)
        widget = overlay.widget
        with qtbot.waitSignal(service.captured) as signal:
            QTest.mousePress(
                widget,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                QPoint(10, 10),
            )
            QTest.mouseMove(widget, QPoint(60, 50))
            QTest.mouseRelease(
                widget,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.ShiftModifier,
                QPoint(110, 90),
            )
        capture = CaptureOf.signal(signal)
        assert capture.mode is CaptureMode.REGION
        assert capture.output is ClickOutput.SAVE

    def test_a_plain_click_follows_the_after_capture_settings(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """No modifier: the usual actions."""
        service.capture_region()
        overlay = Overlay(service)
        with qtbot.waitSignal(service.captured) as signal:
            overlay.click((200, 200))
        assert CaptureOf.signal(signal).output is ClickOutput.DEFAULT

    def test_configured_gestures_replace_the_defaults(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """Settings can give Shift a whole-pane scrolling capture to the clipboard."""
        service.set_gestures(
            ClickGestures(
                shift=ClickAction(ClickTarget.SCROLL_ALL, ClickOutput.CLIPBOARD)
            )
        )
        service.capture_region()
        overlay = Overlay(service)
        with qtbot.waitSignal(service.scroll_requested) as signal:
            overlay.click((200, 200), modifier=Qt.KeyboardModifier.ShiftModifier)
        assert (signal.args or [])[2:] == [True, ClickOutput.CLIPBOARD]

    def test_holding_a_modifier_shows_its_action(self, service: CaptureService) -> None:
        """Pressing and letting go of Alt updates what a click would do."""
        service.capture_region()
        widget = Overlay(service).widget
        QTest.keyPress(widget, Qt.Key.Key_Alt, Qt.KeyboardModifier.AltModifier)
        assert widget.action() == ClickAction(output=ClickOutput.CLIPBOARD)
        assert widget.action().describe() == "Clipboard only"
        QTest.keyRelease(widget, Qt.Key.Key_Alt, Qt.KeyboardModifier.NoModifier)
        assert widget.action().is_plain
        service.cancel()


class TestImmediateCaptures:
    """Full screen, active window, and repeat."""

    def test_fullscreen_captures_only_the_cursor_monitor(
        self, windows: FakeWindows, qtbot: QtBot
    ) -> None:
        """UX-CAP-07: only the monitor under the cursor, immediately, no overlay."""
        screen = QGuiApplication.primaryScreen().geometry()
        wide = WideDesktop(extra=Rect(screen.width(), 0, 500, screen.height()))
        service = CaptureService(wide, windows)
        QCursor.setPos(screen.center())

        with qtbot.waitSignal(service.captured) as signal:
            service.capture_fullscreen()

        capture = CaptureOf.signal(signal)
        assert capture.mode is CaptureMode.FULLSCREEN
        assert (capture.image.width(), capture.image.height()) == (
            screen.width(),
            screen.height(),
        )
        assert capture.area == Rect(0, 0, screen.width(), screen.height())
        assert not service.is_selecting

    def test_active_window_uses_its_bounds(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """UX-CAP-08: the foreground window is captured immediately."""
        with qtbot.waitSignal(service.captured) as signal:
            service.capture_active_window()

        capture = CaptureOf.signal(signal)
        assert capture.title == "Editor"
        assert (capture.image.width(), capture.image.height()) == (600, 400)

    def test_no_active_window_reports_failure(
        self, service: CaptureService, windows: FakeWindows, qtbot: QtBot
    ) -> None:
        """UX-G-05: a capture that can't happen says why."""
        windows.active = None

        with qtbot.waitSignal(service.failed) as signal:
            service.capture_active_window()

        assert "no active window" in signal.args[0]

    def test_screen_failure_reports_and_leaves_no_overlay(
        self, service: CaptureService, desktop: FakeDesktop, qtbot: QtBot
    ) -> None:
        """If the screen can't be read, the user is told and nothing is left on screen.

        UX-G-05.
        """
        desktop.fail = True

        with qtbot.waitSignal(service.failed):
            service.capture_region()

        assert not service.is_selecting

    def test_repeat_region_recaptures_same_area_without_overlay(
        self, service: CaptureService, desktop: FakeDesktop, qtbot: QtBot
    ) -> None:
        """Repeat after a region capture grabs the same area from a fresh screen.

        UX-CAP-09.
        """
        service.capture_region()
        with qtbot.waitSignal(service.captured) as first:
            Overlay(service).drag((90, 90), (160, 140))

        with qtbot.waitSignal(service.captured) as second:
            service.repeat_last()

        a = CaptureOf.signal(first)
        b = CaptureOf.signal(second)
        assert b.area == a.area
        assert not service.is_selecting
        assert desktop.frames == 2
        assert b.image.pixelColor(2, 2) != a.image.pixelColor(2, 2)

    def test_repeat_clicked_window_keeps_its_title(
        self, service: CaptureService, qtbot: QtBot
    ) -> None:
        """Repeating a clicked-window capture keeps the window's title for naming.

        UX-CAP-09.
        """
        service.capture_region()
        with qtbot.waitSignal(service.captured) as first:
            Overlay(service).click((110, 110))

        with qtbot.waitSignal(service.captured) as second:
            service.repeat_last()

        assert CaptureOf.signal(first).mode is CaptureMode.WINDOW
        assert CaptureOf.signal(second).title == "Editor"

    def test_repeat_with_nothing_to_repeat_opens_overlay(
        self, service: CaptureService
    ) -> None:
        """UX-CAP-09: with no prior capture, repeat behaves like the region hotkey."""
        service.repeat_last()

        assert service.is_selecting

    def test_repeat_after_active_window_follows_new_foreground(
        self, service: CaptureService, windows: FakeWindows, qtbot: QtBot
    ) -> None:
        """Repeating an active-window capture captures whichever window is now active.

        UX-CAP-09.
        """
        with qtbot.waitSignal(service.captured):
            service.capture_active_window()
        windows.active = windows.windows[0]

        with qtbot.waitSignal(service.captured) as signal:
            service.repeat_last()

        assert CaptureOf.signal(signal).title == "Dialog"

    def test_repeat_fullscreen(self, service: CaptureService, qtbot: QtBot) -> None:
        """UX-CAP-09: repeating a full-screen capture captures the full screen again."""
        with qtbot.waitSignal(service.captured):
            service.capture_fullscreen()

        with qtbot.waitSignal(service.captured) as signal:
            service.repeat_last()

        assert CaptureOf.signal(signal).mode is CaptureMode.FULLSCREEN


class TwoMonitors:
    """Overlays for two side-by-side 400 x 300 monitors sharing one selection."""

    def __init__(self, windows: Sequence[FakeWindow] = ()) -> None:
        image = QImage(800, 300, QImage.Format.Format_RGB32)
        image.fill(QColor(200, 200, 200))
        self.frozen = FrozenScreen(image, Rect(0, 0, 800, 300))
        screens = [
            ScreenGeometry(name, bounds, bounds, 1.0)
            for name, bounds in (
                ("left", Rect(0, 0, 400, 300)),
                ("right", Rect(400, 0, 400, 300)),
            )
        ]
        self.shared = SharedSelection(screens)
        self.left, self.right = (
            SelectionOverlay(
                geometry,
                QGuiApplication.primaryScreen(),
                self.frozen,
                windows,
                show_magnifier=False,
                shared=self.shared,
            )
            for geometry in screens
        )
        self.regions: list[Rect] = []
        for overlay in (self.left, self.right):
            overlay.region_chosen.connect(
                lambda area, _output: self.regions.append(area)
            )
            overlay.show()

    def close(self) -> None:
        """Close both overlays."""
        for overlay in (self.left, self.right):
            overlay.close()


@pytest.fixture
def two_monitors() -> Iterator[TwoMonitors]:
    """Two monitors with nothing on them."""
    monitors = TwoMonitors()
    yield monitors
    monitors.close()


class TestAcrossMonitors:
    """One selection that spans monitors, driven from either of them."""

    def test_drag_continues_onto_the_next_monitor(
        self, two_monitors: TwoMonitors
    ) -> None:
        """UX-CAP-02, UX-CAP-03: a drag can cross from one monitor to the next."""
        left = two_monitors.left
        no_mods = Qt.KeyboardModifier.NoModifier
        QTest.mousePress(left, Qt.MouseButton.LeftButton, no_mods, QPoint(300, 50))
        # The pressed overlay keeps the mouse, so its positions run off its edge
        for x in (340, 420, 500):
            QTest.mouseMove(left, QPoint(x, 150))

        assert left.selection() == Rect(300, 50, 100, 101)
        assert two_monitors.right.selection() == Rect(0, 50, 101, 101)
        QTest.mouseRelease(left, Qt.MouseButton.LeftButton, no_mods, QPoint(500, 150))

        assert two_monitors.regions == [Rect(300, 50, 201, 101)]

    def test_enter_starts_where_the_cursor_is_not_where_focus_is(
        self, two_monitors: TwoMonitors
    ) -> None:
        """UX-CAP-15: Enter works on every monitor, whichever overlay has focus."""
        left, right = two_monitors.left, two_monitors.right
        QTest.mouseMove(right, QPoint(20, 30))  # Pointer on the right monitor

        QTest.keyClick(left, Qt.Key.Key_Return)  # Focus still on the left one
        QTest.mouseMove(right, QPoint(120, 130))
        QTest.keyClick(left, Qt.Key.Key_Return)

        assert two_monitors.regions == [Rect(420, 30, 101, 101)]

    def test_enter_selection_can_cross_monitors_and_end_with_a_click(
        self, two_monitors: TwoMonitors
    ) -> None:
        """UX-CAP-15: start with Enter on one monitor, click to finish on another."""
        left, right = two_monitors.left, two_monitors.right
        QTest.mouseMove(left, QPoint(350, 40))
        QTest.keyClick(left, Qt.Key.Key_Return)
        QTest.mouseMove(right, QPoint(60, 90))

        QTest.mouseClick(
            right,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            QPoint(60, 90),
        )

        assert two_monitors.regions == [Rect(350, 40, 111, 51)]

    def test_click_on_empty_desktop_captures_the_clicked_monitor(
        self, two_monitors: TwoMonitors
    ) -> None:
        """UX-CAP-04: a click where no window is captures that monitor."""
        right = two_monitors.right
        QTest.mouseMove(right, QPoint(60, 90))

        QTest.mouseClick(
            right,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            QPoint(60, 90),
        )

        assert two_monitors.regions == [Rect(400, 0, 400, 300)]


class TestMixedScaling:
    """Monitors with different scale factors map to the right physical pixels."""

    def test_positions_map_per_monitor(self) -> None:
        """A 200% monitor beside a 100% one: each scales from its own corner."""
        hidpi = ScreenGeometry(
            "laptop", Rect(0, 0, 1920, 1080), Rect(0, 0, 3840, 2160), 2.0
        )
        normal = ScreenGeometry(
            "monitor", Rect(3840, 0, 1920, 1080), Rect(3840, 0, 1920, 1080), 1.0
        )
        shared = SharedSelection([hidpi, normal])

        assert shared.to_physical(Point(1000, 500)) == Point(2000, 1000)
        assert shared.to_physical(Point(3900, 10)) == Point(3900, 10)
        # Between the two in Qt's coordinates: snap to the nearer monitor's edge
        assert shared.to_physical(Point(2000, 10)) == Point(3840, 20)

    def test_shared_edge_belongs_to_the_monitor_it_starts(self) -> None:
        """The first column of a scaled monitor maps with that monitor's scale."""
        normal = ScreenGeometry(
            "monitor", Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1080), 1.0
        )
        hidpi = ScreenGeometry(
            "laptop", Rect(1920, 0, 1920, 1080), Rect(1920, 0, 3840, 2160), 2.0
        )
        shared = SharedSelection([normal, hidpi])

        assert shared.to_physical(Point(1920, 200)) == Point(1920, 400)
        assert shared.to_physical(Point(1919, 200)) == Point(1919, 200)

    def test_drag_from_scaled_monitor_onto_unscaled_one(self) -> None:
        """UX-CAP-03: the area spans both monitors in physical pixels."""
        hidpi = ScreenGeometry(
            "laptop", Rect(0, 0, 1920, 1080), Rect(0, 0, 3840, 2160), 2.0
        )
        normal = ScreenGeometry(
            "monitor", Rect(3840, 0, 1920, 1080), Rect(3840, 0, 1920, 1080), 1.0
        )
        shared = SharedSelection([hidpi, normal])

        shared.press(shared.to_physical(Point(1800, 100)))
        area = shared.release(shared.to_physical(Point(4000, 300)))

        assert area == Rect(3600, 200, 401, 101)


class TestSpanningWindows:
    """A window that spans monitors is highlighted on every monitor it covers."""

    def test_hovering_lights_up_the_whole_window_across_monitors(self) -> None:
        """UX-CAP-04: the part of the window on the other monitor is undimmed too."""
        spanning = FakeWindow("Spreadsheet", Rect(300, 50, 200, 100))
        monitors = TwoMonitors([spanning])
        left, right = monitors.left, monitors.right

        QTest.mouseMove(left, QPoint(350, 100))

        undimmed = QColor(200, 200, 200)
        right_pixels = right.grab().toImage()
        assert right_pixels.pixelColor(50, 100) == undimmed  # Inside, on the right
        assert right_pixels.pixelColor(150, 100) != undimmed  # Outside stays dim
        QTest.mouseMove(left, QPoint(50, 250))
        assert right.grab().toImage().pixelColor(50, 100) != undimmed
        monitors.close()


type Closing = list[SelectionOverlay]


@pytest.fixture
def closing() -> Iterator[Closing]:
    """Overlays to close even if the test fails; a leftover takes later input."""
    overlays: Closing = []
    yield overlays
    for overlay in overlays:
        overlay.close()


class TestHintLabel:
    """The label naming the window and what a click would do."""

    LONG_TITLE = "A document with a very long name - " * 20
    BOTTOM_LEFT = QRect(0, 260, 400, 40)

    @staticmethod
    def _point(overlay: SelectionOverlay, at: tuple[int, int]) -> None:
        """Move the pointer; Qt drops a move to where it already is."""
        QTest.mouseMove(overlay, QPoint(at[0] + 1, at[1] + 1))
        QTest.mouseMove(overlay, QPoint(*at))
        # Qt can still report a key an earlier test's click held
        QTest.keyRelease(overlay, Qt.Key.Key_Control, Qt.KeyboardModifier.NoModifier)

    @staticmethod
    def _changed(before: QImage, after: QImage, area: QRect) -> bool:
        return before.copy(area) != after.copy(area)

    @pytest.mark.parametrize("title", ["Editor", LONG_TITLE])
    def test_modifier_hint_shows_on_a_window_filling_a_monitor(
        self, title: str, closing: Closing
    ) -> None:
        """UX-CAP-04, UX-CAP-20: maximized without a taskbar, any title length."""
        monitors = TwoMonitors([FakeWindow(title, Rect(400, 0, 400, 300))])
        closing.extend((monitors.left, monitors.right))
        right = monitors.right
        self._point(right, (200, 150))
        plain = right.grab().toImage()
        assert plain.pixelColor(3, 285).lightness() < 100  # The label's background

        QTest.keyPress(right, Qt.Key.Key_Control, Qt.KeyboardModifier.ControlModifier)

        held = right.grab().toImage()
        # Let go before asserting: Qt remembers the key for the next test
        QTest.keyRelease(right, Qt.Key.Key_Control, Qt.KeyboardModifier.NoModifier)
        assert self._changed(plain, held, self.BOTTOM_LEFT)

    def test_label_leaves_the_corner_the_pointer_is_in(self, closing: Closing) -> None:
        """UX-CAP-04: pointing at the bottom left moves the label to the top."""
        monitors = TwoMonitors([FakeWindow("Editor", Rect(400, 0, 400, 300))])
        closing.extend((monitors.left, monitors.right))
        right = monitors.right
        self._point(right, (200, 150))
        away = right.grab().toImage()

        self._point(right, (5, 285))

        near = right.grab().toImage()
        assert near.pixelColor(3, 15).lightness() < 100
        assert away.pixelColor(3, 15).lightness() > 150

    def test_magnifier_does_not_cover_the_label(self, closing: Closing) -> None:
        """UX-CAP-04, UX-CAP-06: the label moves out from under the magnifier."""
        screen = ScreenGeometry("only", Rect(0, 0, 400, 300), Rect(0, 0, 400, 300), 1.0)
        image = QImage(400, 300, QImage.Format.Format_RGB32)
        image.fill(QColor(200, 200, 200))
        overlay = SelectionOverlay(
            screen,
            QGuiApplication.primaryScreen(),
            FrozenScreen(image, screen.physical),
            [FakeWindow("Editor", screen.physical)],
            show_magnifier=True,
        )
        closing.append(overlay)
        overlay.show()
        self._point(overlay, (10, 124))  # The magnifier reaches y = 292

        assert overlay.grab().toImage().pixelColor(3, 15).lightness() < 100

    def test_scrolling_chooser_keeps_the_label_off_its_instructions(
        self, closing: Closing
    ) -> None:
        """UX-CAP-17: the window's title shows above the strip at the bottom."""
        screen = ScreenGeometry("only", Rect(0, 0, 400, 300), Rect(0, 0, 400, 300), 1.0)
        image = QImage(400, 300, QImage.Format.Format_RGB32)
        image.fill(QColor(200, 200, 200))
        overlay = PointOverlay(
            screen,
            QGuiApplication.primaryScreen(),
            FrozenScreen(image, screen.physical),
            [FakeWindow("Editor", screen.physical)],
            show_magnifier=False,
        )
        closing.append(overlay)
        overlay.show()
        self._point(overlay, (200, 100))

        assert overlay.grab().toImage().pixelColor(3, 240).lightness() < 100
