"""Choose a scrolling panel with a click, then run one helper for it."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar, Final, override

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QGuiApplication,
    QImage,
    QKeyEvent,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QApplication

from verdiclip.capture.gestures import ClickAction, ClickOutput
from verdiclip.capture.grabber import ScreenSource
from verdiclip.capture.models import ScreenGeometry, ScreenLayout
from verdiclip.capture.overlay import (
    SelectionOverlay,
    SharedSelection,
    paint_panel,
    take_foreground,
)
from verdiclip.capture.scroll_helper import ScrollHelper
from verdiclip.capture.scrolling import CANCELLED, ScrollResult
from verdiclip.capture.service import WindowSource
from verdiclip.capture.stop_button import StopButton
from verdiclip.design import CAPTURE_MARK
from verdiclip.exceptions import AppError, CaptureError
from verdiclip.geometry import Point, Rect
from verdiclip.platform.hotkeys import Hotkey, HotkeyService
from verdiclip.touch.action_bar import BarAction
from verdiclip.touch.contact import TOUCH_SLOP

_CANCEL_ACTION = "scroll_cancel"
# Let the chooser disappear from the screen before the helper looks at it.
_HANDOFF_MS = 150
_MARKER_RADIUS: Final = 18
_STRIP_PADDING: Final = 18
_STRIP_HEIGHT: Final = 44  # The instructions along the bottom edge
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ScrollingCapture:
    """A completed tall image, never a recapturable desktop rectangle."""

    image: QImage
    title: str
    taken_at: datetime
    warning: str = ""
    output: ClickOutput = ClickOutput.DEFAULT
    # Display scaling of the monitor the panel was on; None if unknown
    scale: float | None = None
    by_touch: bool = False


class PointOverlay(SelectionOverlay):
    """Select one physical point with a click or Enter.

    A click captures from the top; Ctrl+click from the current position. A tap
    marks the panel, and buttons ask where to start.
    """

    draws_areas: ClassVar[bool] = False

    chosen = Signal(object, bool)  # Point (physical), from the top

    @override
    def _finish(
        self, at: Point, modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier
    ) -> None:
        # Every click here is a scrolling capture; Ctrl alone means "from here".
        self.shared.release(at)
        here = modifiers & Qt.KeyboardModifier.ControlModifier and not (
            modifiers & Qt.KeyboardModifier.AltModifier
        )
        self.chosen.emit(at, not here)

    @override
    def action(self) -> ClickAction:
        # The chooser has its own fixed meaning for modifiers; show no hint.
        return ClickAction()

    @override
    def label_room(self) -> Rect:
        return Rect(0, 0, self.width(), max(self.height() - _STRIP_HEIGHT, 0))

    @override
    def _again(self, before: Point, at: Point) -> bool:
        # The panel is found at the exact point, so a tap elsewhere in the same
        # window may mean another panel
        return before.distance_to(at) < 2 * TOUCH_SLOP * self.screen_geometry.scale

    @override
    def confirm(self, action: ClickAction | None = None) -> None:
        self._choose(from_top=True)

    def _choose(self, *, from_top: bool) -> None:
        picked = self.shared.touch.picked
        if picked is not None:
            self.shared.move_to(picked.at)  # Names the capture after its window
            self.chosen.emit(picked.at, from_top)

    @override
    def touch_buttons(self) -> list[BarAction]:
        cancel = BarAction("Cancel", self.cancelled.emit)
        if self.shared.touch.picked is None:
            return [cancel]
        return [
            cancel,
            BarAction("From here", lambda: self._choose(from_top=False)),
            BarAction("From top", lambda: self._choose(from_top=True), primary=True),
        ]

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            super().keyPressEvent(event)

    @override
    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.shared.touch.picked is not None:
                self.confirm()
            elif not event.isAutoRepeat():
                self.sync_cursor()
                if self.shared.pointer is not None:
                    self._finish(self.shared.pointer)
        else:
            super().keyReleaseEvent(event)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        try:
            picked = self.shared.touch.picked
            if picked is not None:
                at = self.screen_geometry.to_local(picked.at)
                painter.setPen(QPen(CAPTURE_MARK, 3))
                painter.drawEllipse(QPointF(at.x, at.y), _MARKER_RADIUS, _MARKER_RADIUS)
            strip = self.rect().adjusted(0, self.height() - _STRIP_HEIGHT, 0, 0)
            text = (
                "Tap the panel to capture, then choose where to start."
                if self.shared.touch.active
                else "Click: capture the area from the top. Ctrl+click: from here "
                "down. Esc cancels; during the capture it stops and keeps it."
            )
            # A floating panel, as wide as its text where the monitor allows
            spare = strip.width() - painter.fontMetrics().horizontalAdvance(text)
            inset = max(0, spare // 2 - _STRIP_PADDING)
            paint_panel(painter, QRectF(strip.adjusted(inset, 0, -inset, -8)))
            painter.drawText(
                strip.adjusted(0, 0, 0, -8), Qt.AlignmentFlag.AlignCenter, text
            )
        finally:
            painter.end()


class ScrollSelection(QObject):
    """Own the chooser, the Esc shortcut and the helper until one result."""

    state_changed = Signal(bool, bool)  # active, cancelling
    captured = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(  # noqa: PLR0913 - collaborators tests replace
        self,
        screens: ScreenSource,
        windows: WindowSource,
        hotkeys: HotkeyService,
        *,
        helper_factory: Callable[[], ScrollHelper] = ScrollHelper,
        stop_button_factory: Callable[[], StopButton] = StopButton,
        take_foreground: Callable[[int], bool] = take_foreground,
    ) -> None:
        super().__init__()
        self._take_foreground = take_foreground
        self._screens, self._windows, self._hotkeys = screens, windows, hotkeys
        self._helper_factory = helper_factory
        self._helper: ScrollHelper | None = None
        self._stop_button_factory = stop_button_factory
        self._stop_button: StopButton | None = None
        self._by_touch = False
        self._overlays: list[PointOverlay] = []
        self._point: Point | None = None
        self._title = ""
        self._from_top = True
        self._output = ClickOutput.DEFAULT
        self._active = self._cancelled = self._stopping = self._closing = False
        self._launch = QTimer(self)
        self._launch.setSingleShot(True)
        self._launch.timeout.connect(self._start_helper)
        hotkeys.triggered.connect(self._on_hotkey)

    @property
    def busy(self) -> bool:
        """True from the chooser opening until the result is delivered."""
        return self._active

    @property
    def overlays(self) -> tuple[PointOverlay, ...]:
        """Return the currently visible choosers."""
        return tuple(self._overlays)

    @property
    def stop_button(self) -> StopButton | None:
        """Return the on-screen stop button while it shows."""
        return self._stop_button

    def capture(self) -> None:
        """Show the chooser over a frozen screen."""
        if self._active or self._closing:
            return
        self._active, self._cancelled = True, False
        self._output = ClickOutput.DEFAULT
        self.state_changed.emit(True, False)  # noqa: FBT003 - Qt signal
        popup = QApplication.activePopupWidget()
        if popup is not None:
            popup.close()
        try:
            windows = self._windows.visible_windows()
            frozen = self._screens.freeze()
            shared = SharedSelection()
            for screen in QGuiApplication.screens():
                overlay = PointOverlay(
                    ScreenGeometry.from_screen(screen),
                    screen,
                    frozen,
                    windows,
                    show_magnifier=False,
                    shared=shared,
                )
                overlay.chosen.connect(self._selected)
                overlay.cancelled.connect(self.cancel)
                self._overlays.append(overlay)
                overlay.show()
            if not self._overlays:
                raise CaptureError("No screen is available for selection")
            active = next(
                (o for o in self._overlays if o.hovered_window()), self._overlays[0]
            )
            active.take_focus(self._take_foreground)
        except (AppError, OSError) as error:
            self._fail(str(error))

    def _selected(self, point: Point, from_top: bool) -> None:  # noqa: FBT001 - Qt slot
        if not self._active or self._cancelled or self._point is not None:
            return
        window = next(
            (o.hovered_window() for o in self._overlays if o.hovered_window()), None
        )
        self._by_touch = any(o.shared.touch.active for o in self._overlays)
        self._begin(point, window.title if window is not None else "", from_top)

    def start_at(
        self,
        point: Point,
        title: str,
        *,
        from_top: bool = True,
        output: ClickOutput = ClickOutput.DEFAULT,
        by_touch: bool = False,
    ) -> None:
        """Capture the panel at ``point`` without a chooser (from universal capture).

        ``output`` is where the image goes, as the click's modifiers chose.
        ``by_touch`` adds an on-screen stop button, since Esc may be missing.
        """
        if self._active or self._closing:
            return
        self._active, self._cancelled = True, False
        self._output = output
        self._by_touch = by_touch
        self.state_changed.emit(True, False)  # noqa: FBT003 - Qt signal
        self._begin(point, title, from_top)

    def _begin(self, point: Point, title: str, from_top: bool) -> None:  # noqa: FBT001
        self._title = title or "Scrolling capture"
        self._from_top = from_top
        self._point = point
        self._close_overlays()
        if _CANCEL_ACTION not in self._hotkeys.registered and not (
            self._hotkeys.register(_CANCEL_ACTION, Hotkey.parse("escape"))
        ):
            self._fail(
                "Esc is in use by another program, so a scrolling capture could "
                "not be cancelled. Close that program and try again."
            )
            return
        self._launch.start(_HANDOFF_MS)

    def _start_helper(self) -> None:
        if not self._active or self._cancelled or self._point is None:
            return
        self._helper = self._helper_factory()
        self._helper.finished.connect(self._completed)
        try:
            self._helper.start(self._point, from_top=self._from_top)
        except (AppError, OSError) as error:
            self._fail(f"Could not start scrolling capture: {error}")
            return
        if self._by_touch:
            self._show_stop_button(self._point)

    def _show_stop_button(self, point: Point) -> None:
        button = self._stop_button_factory()
        button.clicked.connect(self.stop)
        if button.show_away_from(point, ScreenLayout.current()):
            self._stop_button = button
        else:
            button.deleteLater()

    def _hide_stop_button(self) -> None:
        button, self._stop_button = self._stop_button, None
        if button is not None:
            button.hide()
            button.deleteLater()

    def _completed(self, result: ScrollResult) -> None:
        cancelled, closing, title = self._cancelled, self._closing, self._title
        stopping, output = self._stopping, self._output
        by_touch = self._by_touch
        scale = ScreenLayout.scale_at(self._point) if self._point is not None else None
        self._end()
        if closing or cancelled or (stopping and result.message == CANCELLED):
            pass  # Stopped before anything was captured: like a cancel
        elif result.image is not None:
            self.captured.emit(
                ScrollingCapture(
                    result.image,
                    title,
                    datetime.now().astimezone(),
                    result.warning,
                    output,
                    scale,
                    by_touch=by_touch,
                )
            )
        else:
            self.failed.emit(result.message or "Scrolling capture stopped")
        self.finished.emit()

    def cancel(self) -> None:
        """Stop choosing or capturing; nothing is delivered."""
        if not self._active:
            return
        self._cancelled = True
        self._hide_stop_button()
        self.state_changed.emit(True, True)  # noqa: FBT003 - Qt signal
        self._launch.stop()
        self._close_overlays()
        if self._helper is not None:
            self._helper.cancel()
        else:
            self._end()
            self.finished.emit()

    def stop(self) -> None:
        """Esc: end a running capture early and keep it; before that, cancel."""
        if not self._active:
            return
        if self._helper is None or self._cancelled:
            self.cancel()
            return
        if not self._stopping:
            self._stopping = True
            self._hide_stop_button()
            self.state_changed.emit(True, True)  # noqa: FBT003 - Qt signal
            self._helper.stop()

    def shutdown(self) -> None:
        """Kill any running helper before the application closes."""
        self._closing = self._cancelled = True
        self._launch.stop()
        self._close_overlays()
        if self._helper is not None:
            try:
                self._helper.shutdown()  # Emits finished -> _completed -> _end
            except AppError:
                # The app stays open; later captures must not be refused.
                self._closing = False
                raise
        elif self._active:
            self._end()

    def _fail(self, message: str) -> None:
        self._end()
        self.failed.emit(message)
        self.finished.emit()

    def _end(self) -> None:
        self._hide_stop_button()
        self._by_touch = False
        self._launch.stop()
        self._close_overlays()
        self._hotkeys.unregister(_CANCEL_ACTION)
        helper, self._helper = self._helper, None
        if helper is not None:
            helper.deleteLater()
        self._point = None
        self._stopping = False
        if self._active:
            self._active = False
            self.state_changed.emit(False, self._cancelled)  # noqa: FBT003 - Qt signal

    def _on_hotkey(self, action: str) -> None:
        if action == _CANCEL_ACTION:
            self.stop()

    def _close_overlays(self) -> None:
        for overlay in self._overlays:
            overlay.dismiss()
        self._overlays.clear()
