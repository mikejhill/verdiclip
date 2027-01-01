"""Full-screen overlays for universal capture, one per monitor.

Drag for a region, click for a window; held modifiers choose a scrolling
capture or where the image goes (see ``ClickGestures``). A finger selects
first and confirms with on-screen buttons (see ``TouchSelection``).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from typing import ClassVar, Final, Protocol, override

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QCursor,
    QEventPoint,
    QFont,
    QFontInfo,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QScreen,
    QShowEvent,
    QTouchEvent,
)
from PySide6.QtWidgets import QWidget

from verdiclip.capture.gestures import (
    ClickAction,
    ClickGestures,
    ClickOutput,
    ClickTarget,
)
from verdiclip.capture.grabber import FrozenScreen
from verdiclip.capture.label import label_text, place_label
from verdiclip.capture.models import ScreenGeometry
from verdiclip.capture.pointer import (
    PointerControl,
    QtPointer,
    pixel_of,
    pixels_between,
    step,
    system_pointer,
    to_logical,
)
from verdiclip.capture.touch import (
    HANDLES,
    TouchSelection,
    place_readout,
    touch_actions,
)
from verdiclip.design import CAPTURE_MARK, PANEL, PANEL_TEXT
from verdiclip.geometry import Point, Rect
from verdiclip.platform.windows import bring_to_front
from verdiclip.touch.action_bar import ActionBar, BarAction
from verdiclip.touch.contact import (
    HANDLE_REACH,
    TOUCH_HANDLE_PX,
    TOUCH_SETTLE_MS,
    HoldTimer,
    from_finger,
)

logger = logging.getLogger(__name__)

DRAG_THRESHOLD: Final = 3.0
_SAME_POINT: Final = 0.01  # Physical px: float error, not a mouse move
_MAX_STEPS: Final = 64  # Arrow steps whose late echoes are still recognized
MAGNIFIER_SOURCE_PX: Final = 31  # Odd, so the cursor pixel sits dead center
MAGNIFIER_ZOOM: Final = 4
MAGNIFIER_OFFSET: Final = 24
READOUT_HEIGHT: Final = 20
DIM: Final = QColor(0, 0, 0, 110)
LABEL_PADDING: Final = 10
PANEL_RADIUS: Final = 6
RETICLE: Final = QColor(255, 0, 0, 140)
GUIDE: Final = QColor(255, 255, 255, 140)
_CTRL: Final = Qt.KeyboardModifier.ControlModifier
_ALT: Final = Qt.KeyboardModifier.AltModifier
_SHIFT: Final = Qt.KeyboardModifier.ShiftModifier
_MODIFIER_FLAGS: Final = {
    Qt.Key.Key_Control: _CTRL,
    Qt.Key.Key_Alt: _ALT,
    Qt.Key.Key_Shift: _SHIFT,
}
MODIFIER_KEYS: Final = frozenset(_MODIFIER_FLAGS)


def take_foreground(handle: int) -> bool:
    """Make ``handle`` the window Windows sends keys to, if Qt uses real windows."""
    return QGuiApplication.platformName() != "windows" or bring_to_front(handle)


def resolve_action(
    gestures: ClickGestures, modifiers: Qt.KeyboardModifier
) -> ClickAction:
    """Return the action ``gestures`` assigns to the held ``modifiers``."""
    return gestures.resolve(
        ctrl=bool(modifiers & _CTRL),
        alt=bool(modifiers & _ALT),
        shift=bool(modifiers & _SHIFT),
    )


class WindowTarget(Protocol):
    """A window the user can click to capture."""

    @property
    def title(self) -> str:
        """Window title."""

    @property
    def bounds(self) -> Rect:
        """Window rectangle in physical desktop pixels."""


class SharedSelection(QObject):
    """The pointer and the drag, shared by the overlays on every monitor.

    Positions are physical desktop pixels, so a selection can start on one
    monitor and end on another, even when the monitors' scales differ.
    """

    changed = Signal()

    def __init__(self, screens: Sequence[ScreenGeometry] = ()) -> None:
        super().__init__()
        self._screens = list(screens)
        self._pointer: Point | None = None
        self._anchor: Point | None = None
        self._dragging = False
        self._modifiers = Qt.KeyboardModifier.NoModifier
        self._steps: list[tuple[Point, Point]] = []  # Arrow targets, Qt echoes
        self._still_on: Callable[[], bool] | None = None
        self._touch = TouchSelection()
        self._touched: ScreenGeometry | None = None

    @property
    def touch(self) -> TouchSelection:
        """Return what a finger has selected."""
        return self._touch

    @property
    def touched(self) -> ScreenGeometry | None:
        """Return the monitor last touched, where the touch buttons show."""
        return self._touched

    def begin_touch(self, screen: ScreenGeometry) -> None:
        """Let a finger on ``screen`` take over from an unfinished mouse press."""
        self._touched = screen
        self._anchor = None
        self._dragging = False

    def end_touch(self) -> None:
        """Drop the touch selection: the mouse took over."""
        self._touch = TouchSelection()
        self._touched = None
        self.changed.emit()

    @property
    def modifiers(self) -> Qt.KeyboardModifier:
        """Return the Ctrl, Alt and Shift keys last seen held."""
        return self._modifiers

    def set_modifiers(self, modifiers: Qt.KeyboardModifier) -> None:
        """Record the held Ctrl, Alt and Shift keys, so every overlay shows them."""
        held = modifiers & (_CTRL | _ALT | _SHIFT)
        if held != self._modifiers:
            self._modifiers = held
            self.changed.emit()

    @property
    def screens(self) -> tuple[ScreenGeometry, ...]:
        """Return the monitors positions are mapped across."""
        return tuple(self._screens)

    def add_screen(self, screen: ScreenGeometry) -> None:
        """Include ``screen`` when mapping positions."""
        if screen not in self._screens:
            self._screens.append(screen)

    @property
    def pointer(self) -> Point | None:
        """Return the pointer position, or None before it is known."""
        return self._pointer

    @property
    def pressed(self) -> bool:
        """True between a press (mouse or ``Enter``) and its release."""
        return self._anchor is not None

    @property
    def dragging(self) -> bool:
        """True once the pointer has moved past the drag threshold since the press."""
        return self._dragging

    def area(self) -> Rect | None:
        """Return the dragged pixels, while dragging.

        The pixels under the press and the pointer are both included: they are
        the ones the magnifier's reticle outlined.
        """
        if not self._dragging or self._anchor is None or self._pointer is None:
            return None
        return pixels_between(self._anchor, self._pointer)

    def screen_at(self, physical: Point) -> ScreenGeometry | None:
        """Return the monitor showing ``physical``, if any.

        Qt's rounded logical size can leave a monitor's real last row or column
        outside its rectangle, so a pixel no monitor covers belongs to one
        within a pixel of it.
        """
        covering = next(
            (s for s in self._screens if _covers(s.physical, physical)), None
        )
        if covering is not None:
            return covering
        return next(
            (
                s
                for s in self._screens
                if _clamp(physical, s.physical).distance_to(physical) <= 1
            ),
            None,
        )

    def to_physical(self, logical: Point) -> Point:
        """Map a Qt global position to physical pixels on the nearest monitor.

        Qt keeps each monitor's top-left at its physical position and scales
        only its size, so the monitor holding a global position is found in
        logical space (the right and bottom edges belong to the next monitor),
        then the offset from its corner is scaled.
        """
        screen = next((s for s in self._screens if _covers(s.logical, logical)), None)
        if screen is None:  # Off every monitor (a gap): snap to the nearest
            screen = min(
                self._screens,
                key=lambda s: _clamp(logical, s.logical).distance_to(logical),
            )
        return screen.to_physical(
            _clamp(logical, screen.logical) - screen.logical.top_left
        )

    def near_a_screen(self, physical: Point) -> bool:
        """Return True if ``physical`` is on a monitor or within a pixel of one."""
        return any(
            _clamp(physical, s.physical).distance_to(physical) <= 1
            for s in self._screens
        )

    def warped(self, target: Point, still_on: Callable[[], bool]) -> None:
        """Note that an arrow key put the pointer on the pixel ``target``.

        A mouse event on ``target`` is its echo. Qt may instead report the
        whole logical pixel it moved to, up to a logical pixel away at
        fractional scales, and echoes of earlier steps in a quick run of
        presses can arrive after later steps. While ``still_on()`` says the
        pointer has not left the latest step, such events resolve to it; once
        it has, the run ends and events are taken as they come. This holds on
        every monitor.
        """
        echo = target
        if self._screens:
            logical = to_logical(target, self._screens)
            echo = self.to_physical(Point(logical.x(), logical.y()))
        self._still_on = still_on
        self._steps = [*self._steps[-(_MAX_STEPS - 1) :], (target, echo)]

    def resolve(self, physical: Point, *, history: bool = True) -> Point:
        """Return ``physical``, or the latest arrow-key pixel it is an echo of.

        Without ``history`` (clicks), only the latest step's own echo counts,
        so a click queued at an earlier step's pixel keeps its position.
        """
        if not self._steps:
            return physical
        if self._still_on is None or not self._still_on():
            self._steps = []  # The pointer has left the steps: events are real
            return physical
        steps = self._steps if history else self._steps[-1:]
        if any(
            pixel_of(physical) == target
            or self._within_logical_pixel(physical, target)
            or _lands(physical, echo)
            for target, echo in steps
        ):
            return self._steps[-1][0]
        return physical  # An older event; echoes may follow

    def _within_logical_pixel(self, physical: Point, target: Point) -> bool:
        """Return True if ``physical`` is less than a logical pixel from ``target``."""
        screen = self.screen_at(target)
        reach = screen.scale if screen is not None else 1.0
        return abs(physical.x - target.x) < reach and abs(physical.y - target.y) < reach

    def move_to(self, physical: Point) -> None:
        """Move the pointer; a press becomes a drag past the threshold."""
        self._track(physical)
        self.changed.emit()

    def press(self, physical: Point) -> None:
        """Start a selection at ``physical``."""
        self._pointer = self._anchor = physical
        self._dragging = False
        self.changed.emit()

    def release(self, physical: Point) -> Rect | None:
        """End the press at ``physical``; return the dragged area (None for a click)."""
        self._track(physical)
        area = self.area()
        self._anchor = None
        self._dragging = False
        self.changed.emit()
        return area

    def _track(self, physical: Point) -> None:
        """Record the pointer and start dragging once it moves far enough."""
        self._pointer = physical
        if (
            self._anchor is not None
            and self._anchor.distance_to(physical) >= DRAG_THRESHOLD
        ):
            self._dragging = True


def _lands(physical: Point, echo: Point) -> bool:
    """Return True if a Qt event at ``physical`` is the warp mapped back to ``echo``.

    Qt lands on the native pixel nearest its logical warp position.
    """
    landing = Point(math.floor(echo.x + 0.5), math.floor(echo.y + 0.5))
    return pixel_of(physical) == landing or physical.distance_to(echo) < _SAME_POINT


def _covers(area: Rect, point: Point) -> bool:
    """Return True if ``point`` is on ``area`` (right and bottom edges excluded)."""
    return area.left <= point.x < area.right and area.top <= point.y < area.bottom


def _clamp(point: Point, area: Rect) -> Point:
    """Return the point of ``area`` nearest to ``point``."""
    return Point(
        min(max(point.x, area.left), area.right),
        min(max(point.y, area.top), area.bottom),
    )


class SelectionOverlay(QWidget):
    """Shows the frozen screen of one monitor and reports the user's choice.

    Overlays sharing one ``SharedSelection`` act as a single surface: the
    selection and the window highlight continue across monitors, and ``Enter``
    or a click on any of them acts at the pointer wherever it is.
    """

    # Whether a finger can draw an area, or only tap a point
    draws_areas: ClassVar[bool] = True

    region_chosen = Signal(object, object)  # Rect (physical), ClickOutput
    window_chosen = Signal(object, str, object)  # Rect (physical), title, ClickOutput
    # Point (physical), window title, whether to start from the top, ClickOutput
    scroll_chosen = Signal(object, str, bool, object)
    cancelled = Signal()

    def __init__(  # noqa: PLR0913
        self,
        geometry: ScreenGeometry,
        screen: QScreen,
        frozen: FrozenScreen,
        windows: Sequence[WindowTarget],
        *,
        show_magnifier: bool,
        shared: SharedSelection | None = None,
        gestures: ClickGestures | None = None,
        pointer: PointerControl | None = None,
    ) -> None:
        super().__init__(None)
        self._gestures = gestures if gestures is not None else ClickGestures()
        self._geometry = geometry
        self._frozen = frozen
        self._image = frozen.crop(geometry.physical)
        self._image.setDevicePixelRatio(geometry.scale)
        self._windows = list(windows)
        self._show_magnifier = show_magnifier
        self._shared = shared if shared is not None else SharedSelection()
        self._shared.add_screen(geometry)
        self._shared.changed.connect(self._on_shared_changed)
        shared = self._shared  # Not self: no cycle keeping the frozen image alive
        self._pointer = (
            pointer if pointer is not None else system_pointer(lambda: shared.screens)
        )
        self._qt_pointer = QtPointer(lambda: shared.screens)
        self._shown: tuple[object, ...] | None = None
        self._finishing = False
        self._finger_id: int | None = None  # The finger in control
        self._hold = HoldTimer()
        self._on_bar = False
        self._more = False  # The buttons list the Settings → Modifiers actions
        self._bar_state: object = None
        self._bar = ActionBar(self)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setScreen(screen)
        logical = geometry.logical
        self.setGeometry(
            int(logical.x), int(logical.y), int(logical.width), int(logical.height)
        )

    def take_focus(self, take_foreground: Callable[[int], bool]) -> None:
        """Receive the keyboard, even while another app has a menu open.

        Windows then refuses ``activateWindow`` without telling Qt, which
        goes on to report this overlay as active; so Windows is asked too.
        """
        self.raise_()
        self.activateWindow()
        self.setFocus()
        if not take_foreground(int(self.winId())):
            logger.warning("Windows kept the keyboard from the capture overlay")

    def dismiss(self) -> None:
        """Close as part of an owner-controlled completion, without cancelling."""
        self._finishing = True
        self.close()

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        """Let the capture owner terminate the whole session on window close."""
        super().closeEvent(event)
        if not self._finishing:
            self.cancelled.emit()

    @property
    def screen_geometry(self) -> ScreenGeometry:
        """Return the monitor this overlay covers."""
        return self._geometry

    @property
    def action_bar(self) -> ActionBar:
        """Return the touch buttons."""
        return self._bar

    @property
    def shared(self) -> SharedSelection:
        """Return the selection this overlay shares with the other monitors."""
        return self._shared

    def hovered_window(self) -> WindowTarget | None:
        """Return the topmost window under the cursor, if the cursor is here."""
        pointer = self._pointer_here()
        return None if pointer is None else self._window_at(pointer)

    def selection(self) -> Rect | None:
        """Return the part of the dragged rectangle on this monitor (local logical)."""
        area = self._shared.area()
        if area is None:
            return None
        here = area.intersected(self._geometry.physical)
        return None if here.is_empty else self._geometry.local_rect(here)

    # Painting

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the frozen screen, dimming, highlight, crosshair, and magnifier."""
        del event
        painter = QPainter(self)
        try:
            painter.drawImage(QPointF(0, 0), self._image)
            painter.fillRect(self.rect(), DIM)
            if self._shared.touch.active:
                self._paint_touch(painter)
                return
            self._paint_target(painter)
            pointer = self._pointer_here()
            if pointer is not None:
                self._paint_crosshair(painter, pointer)
                if self._show_magnifier:
                    self._paint_loupe(painter, pointer, *self._magnifier_spot(pointer))
        finally:
            painter.end()

    def _paint_target(self, painter: QPainter) -> None:
        """Highlight the dragged region or the window under the pointer."""
        here = self._pointer_here() is not None
        selection = self.selection()
        if selection is not None:
            area = self._shared.area()
            size = ""
            if area is not None and here:
                size = _size_label(area.intersected(self._frozen.bounds))
            hint = self.action().describe(dragging=True) if here else ""
            self._reveal(painter, selection, size, hint)
            return
        window = self._highlighted()
        if window is not None:
            # The title shows on the cursor's monitor; other monitors the
            # window reaches onto light up their part of it
            title = window.title if here else ""
            hint = self.action().describe() if here else ""
            self._reveal(painter, self._geometry.local_rect(window.bounds), title, hint)

    def _paint_touch(self, painter: QPainter) -> None:
        """Show what Capture would take, and what a finger is covering."""
        touch = self._shared.touch
        picked = touch.picked
        if picked is not None:
            area = picked.area
            title = ""
            if area is None:
                window = self._window_at(picked.at)
                title = window.title if window is not None else "Whole screen"
                screen = self._shared.screen_at(picked.at) or self._geometry
                area = window.bounds if window is not None else screen.physical
            else:
                title = _size_label(area)
            here = area.intersected(self._geometry.physical)
            if not here.is_empty:
                label = title if self._shows_bar() else ""
                self._reveal(painter, self._geometry.local_rect(here), label)
            if picked.area is not None:
                self._paint_handles(painter, picked.area)
        if touch.finger is not None and touch.focus is not None:
            self._paint_readout(painter, touch.finger, touch.focus)

    def _paint_handles(self, painter: QPainter, area: Rect) -> None:
        """Draw the handles of a drawn area that are on this monitor."""
        painter.setPen(QPen(CAPTURE_MARK, 2))
        painter.setBrush(Qt.GlobalColor.white)
        size = TOUCH_HANDLE_PX
        for handle in HANDLES:
            at = self._geometry.to_local(handle.on(area))
            painter.drawEllipse(QPointF(at.x, at.y), size / 2, size / 2)

    def _paint_readout(self, painter: QPainter, finger: Point, focus: Point) -> None:
        """Show the point being placed in a corner away from the finger."""
        if self._shared.touched != self._geometry:
            return
        size = self._loupe_size() / self._geometry.scale
        margin = MAGNIFIER_OFFSET
        height = READOUT_HEIGHT + (size + READOUT_HEIGHT if self._show_magnifier else 0)
        touch = self._shared.touch
        spot = place_readout(
            touch.readout_corner,
            Point(size, height),
            Rect(margin, margin, self.width() - 2 * margin, self.height() - 2 * margin),
            self._geometry.to_local(finger),
            [self._geometry.to_local(corner) for corner in touch.moving],
        )
        x, y = round(spot.x), round(spot.y)
        if self._show_magnifier:
            self._paint_loupe(painter, focus, self._pixels(x), self._pixels(y))
        picked = self._shared.touch.picked
        if picked is not None and picked.area is not None:
            box = QRectF(x, y + height - READOUT_HEIGHT, size, READOUT_HEIGHT)
            paint_panel(painter, box)
            painter.drawText(
                box, int(Qt.AlignmentFlag.AlignCenter.value), _size_label(picked.area)
            )

    def _reveal(
        self, painter: QPainter, area: Rect, title: str, hint: str = ""
    ) -> None:
        """Undim ``area``, outline it, and label it with ``title`` and ``hint``."""
        rect = QRectF(area.x, area.y, area.width, area.height)
        painter.drawImage(
            rect,
            self._image,
            QRectF(
                area.x * self._geometry.scale,
                area.y * self._geometry.scale,
                area.width * self._geometry.scale,
                area.height * self._geometry.scale,
            ),
        )
        painter.setPen(QPen(CAPTURE_MARK, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)
        if title or hint:
            self._paint_label(painter, area, title, hint)

    def _paint_label(
        self, painter: QPainter, area: Rect, title: str, hint: str
    ) -> None:
        """Name ``area`` and what finishing now would do, always on this monitor."""
        font = QFont("Segoe UI")
        font.setPixelSize(13)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        room = self.label_room()
        text = label_text(title, hint, metrics, room.width - 2 * LABEL_PADDING)
        size = Point(
            metrics.horizontalAdvance(text) + 2 * LABEL_PADDING, metrics.height() + 10
        )
        spot = place_label(size, area, room, self._label_obstacles())
        box = QRectF(spot.x, spot.y, size.x, size.y)
        paint_panel(painter, box)
        painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter.value), text)

    def label_room(self) -> Rect:
        """Return the part of the overlay where a label can be read."""
        return Rect(0, 0, self.width(), self.height())

    def _label_obstacles(self) -> list[Rect]:
        """Return what a label should not cover or be covered by."""
        if self._shared.touch.active:
            bar = self._bar.geometry()
            shown = self._shows_bar()
            return [Rect(bar.x(), bar.y(), bar.width(), bar.height())] if shown else []
        pointer = self._pointer_here()
        if pointer is None:
            return []
        cursor = self._geometry.to_local(pointer)
        if not self._show_magnifier:
            return [Rect(cursor.x, cursor.y, 0, 0)]
        scale = self._geometry.scale
        x, y = self._magnifier_spot(pointer)
        size = self._loupe_size()
        height = size + self._pixels(READOUT_HEIGHT)
        loupe = Rect(x / scale, y / scale, size / scale, height / scale)
        return [Rect(cursor.x, cursor.y, 0, 0), loupe]

    # The guide lines and the loupe are laid out in this monitor's own pixels.
    # In logical ones, a fractional scale would round their edges differently
    # at each pointer position, so they would change shape as it moves.

    def _pixels(self, logical: float) -> int:
        """Return a logical length as whole physical pixels."""
        return round(logical * self._geometry.scale)

    def _loupe_size(self) -> int:
        """Return the loupe's side: each image pixel is a whole number of pixels."""
        return MAGNIFIER_SOURCE_PX * self._pixels(MAGNIFIER_ZOOM)

    def _pixel_here(self, physical: Point) -> tuple[int, int]:
        """Return the pixel at ``physical``, counted from this monitor's corner."""
        pixel = pixel_of(physical) - self._geometry.physical.top_left
        return int(pixel.x), int(pixel.y)

    def _use_pixels(self, painter: QPainter) -> None:
        """Make ``painter`` count in physical pixels, until it is restored."""
        painter.scale(1 / self._geometry.scale, 1 / self._geometry.scale)

    def _paint_crosshair(self, painter: QPainter, pointer: Point) -> None:
        """Draw guide lines one pixel thick along the pointer's column and row."""
        if self._shared.dragging:
            return
        x, y = self._pixel_here(pointer)
        here = self._geometry.physical
        pen = QPen(GUIDE, 1)
        pen.setDashPattern([self._pixels(4), self._pixels(2)])
        painter.save()
        self._use_pixels(painter)
        painter.setPen(pen)
        painter.drawLine(x, 0, x, int(here.height))
        painter.drawLine(0, y, int(here.width), y)
        painter.restore()

    def _magnifier_spot(self, pointer: Point) -> tuple[int, int]:
        """Return the loupe's top left: beside ``pointer``, inside the monitor.

        Like the loupe, it is in physical pixels from the monitor's corner.
        """
        size = self._loupe_size()
        height = size + self._pixels(READOUT_HEIGHT)
        offset = self._pixels(MAGNIFIER_OFFSET)
        at_x, at_y = self._pixel_here(pointer)
        x, y = at_x + offset, at_y + offset
        if x + size > self._geometry.physical.width:
            x = at_x - offset - size
        if y + height > self._geometry.physical.height:
            y = at_y - offset - height
        return x, y

    def _paint_loupe(self, painter: QPainter, focus: Point, x: int, y: int) -> None:
        """Draw the pixels around ``focus`` enlarged, with the corner at ``x``, ``y``.

        All but ``focus``, a desktop position, is in physical pixels from the
        monitor's corner.
        """
        pixel = pixel_of(focus)
        half = MAGNIFIER_SOURCE_PX // 2
        patch = self._patch(
            Rect(
                pixel.x - half, pixel.y - half, MAGNIFIER_SOURCE_PX, MAGNIFIER_SOURCE_PX
            )
        )
        scale = self._geometry.scale
        size = self._loupe_size()
        radius = PANEL_RADIUS * scale
        target = QRectF(x, y, size, size)
        coords = QRectF(x, y + size, size, self._pixels(READOUT_HEIGHT))
        frame = target.united(coords)
        rounded = QPainterPath()
        rounded.addRoundedRect(frame, radius, radius)
        painter.save()
        self._use_pixels(painter)
        painter.save()
        painter.setClipPath(rounded)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, on=False)
        painter.drawImage(target, patch)
        self._paint_reticle(painter, x, y)
        painter.fillRect(coords, PANEL)
        painter.restore()
        # Dark outer and light inner edge so the loupe reads on any content
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for grow, color, width in ((1.5, PANEL, 1.5), (0.0, Qt.GlobalColor.white, 2)):
            painter.setPen(QPen(color, width * scale))
            out = grow * scale
            painter.drawRoundedRect(
                frame.adjusted(-out, -out, out, out), radius, radius
            )
        painter.restore()
        font = QFont(painter.font())
        font.setPixelSize(self._pixels(QFontInfo(font).pixelSize()))
        painter.setFont(font)
        painter.setPen(PANEL_TEXT)
        painter.drawText(
            coords,
            int(Qt.AlignmentFlag.AlignCenter.value),
            f"{int(pixel.x)}, {int(pixel.y)}",
        )
        painter.restore()

    def _paint_reticle(self, painter: QPainter, x: int, y: int) -> None:
        """Cross the loupe at ``x``, ``y`` with bands framing the center pixel.

        The bands are one source pixel wide and stop one pixel short of the
        center so the pixel under the cursor stays unobscured; its outline
        marks exactly what will be captured.
        """
        cell = self._pixels(MAGNIFIER_ZOOM)
        size = self._loupe_size()
        left = x + MAGNIFIER_SOURCE_PX // 2 * cell
        top = y + MAGNIFIER_SOURCE_PX // 2 * cell
        arm = (MAGNIFIER_SOURCE_PX // 2 - 1) * cell
        line = self._pixels(1)  # Outline thickness, just outside the center cell
        ring = cell + 2 * line
        marks = (
            (x, top, arm, cell),
            (x + size - arm, top, arm, cell),
            (left, y, cell, arm),
            (left, y + size - arm, cell, arm),
            (left - line, top - line, ring, line),
            (left - line, top + cell, ring, line),
            (left - line, top, line, cell),
            (left + cell, top, line, cell),
        )
        for mark in marks:
            painter.fillRect(QRectF(*mark), RETICLE)

    def _patch(self, source: Rect) -> QImage:
        """Return ``source`` pixels from the frozen desktop, black outside it."""
        patch = QImage(
            int(source.width), int(source.height), QImage.Format.Format_RGB32
        )
        patch.fill(Qt.GlobalColor.black)
        inside = source.intersected(self._frozen.bounds)
        if not inside.is_empty:
            painter = QPainter(patch)
            painter.drawImage(
                QPointF(inside.x - source.x, inside.y - source.y),
                self._frozen.crop(inside),
            )
            painter.end()
        return patch

    # Input

    def action(self) -> ClickAction:
        """Return what finishing now would do, given the held modifiers."""
        return resolve_action(self._gestures, self._shared.modifiers)

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Start a selection on left press; cancel on right press.

        A left press while an ``Enter`` selection is open finishes it there,
        and a press after a touch starts over with the mouse.
        """
        if from_finger(event):
            return  # A hold arrives as a right-click, which must not cancel
        if event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._shared.touch.active:
            self._shared.end_touch()
        at = self._physical(event)
        self._shared.set_modifiers(event.modifiers())
        if self._shared.pressed:
            self._finish(at, event.modifiers())
        else:
            self._shared.press(at)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Track the pointer, here or (while pressed) over another monitor.

        A touch selection waits for its buttons, so passing over it with the
        mouse leaves it alone.
        """
        if from_finger(event) or self._shared.touch.picked is not None:
            return
        if self._shared.touch.active:
            if self._shared.touch.down:
                return
            self._shared.end_touch()
        self._shared.set_modifiers(event.modifiers())
        self._shared.move_to(self._physical(event))

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Report a dragged region, a clicked window, or the monitor clicked.

        The held modifiers pick the action from ``ClickGestures``: by default
        Ctrl+click is a scrolling capture of the panel under the pointer from
        the current position down, and Ctrl+Alt+click of the whole pane.
        """
        if from_finger(event):
            return
        if event.button() != Qt.MouseButton.LeftButton or not self._shared.pressed:
            return
        self._finish(self._physical(event), event.modifiers())

    def _finish(
        self, at: Point, modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier
    ) -> None:
        """End the press at ``at``: report a region, a window, or that monitor."""
        action = resolve_action(self._gestures, modifiers)
        area = self._shared.release(at)
        if area is None:
            self._choose_at(at, action)
            return
        # Qt can put the pointer just past the desktop's edge
        area = area.intersected(self._frozen.bounds)
        # Both end pixels count, so a 3 px drag is 4 px wide
        if area.width > DRAG_THRESHOLD and area.height > DRAG_THRESHOLD:
            self.region_chosen.emit(area, action.output)

    def _choose_at(self, at: Point, action: ClickAction) -> None:
        """Report what a click at ``at`` captures."""
        output: ClickOutput = action.output
        window = self._window_at(at)
        if action.target.scrolls:
            title = window.title if window is not None else ""
            from_top = action.target is ClickTarget.SCROLL_ALL
            self.scroll_chosen.emit(at, title or "Scrolling capture", from_top, output)
            return
        if window is not None:
            self.window_chosen.emit(
                window.bounds.intersected(self._frozen.bounds), window.title, output
            )
            return
        screen = self._shared.screen_at(at) or self._geometry
        self.region_chosen.emit(screen.physical, output)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Esc cancels; Enter starts/ends a selection; arrows move 1 px (Ctrl: 10)."""
        self._shared.set_modifiers(_held(event, pressed=True))
        if event.key() in MODIFIER_KEYS:
            return
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            return
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self._enter()
            return
        if self._shared.touch.picked is not None:
            return  # The arrow keys steer the cursor, which touch does not use
        distance = 10 if event.modifiers() & Qt.KeyboardModifier.ControlModifier else 1
        moves = {
            Qt.Key.Key_Left: Point(-distance, 0),
            Qt.Key.Key_Right: Point(distance, 0),
            Qt.Key.Key_Up: Point(0, -distance),
            Qt.Key.Key_Down: Point(0, distance),
        }
        delta = moves.get(Qt.Key(event.key()))
        if delta is None:
            super().keyPressEvent(event)
            return
        self._nudge(delta)

    def _nudge(self, delta: Point) -> None:
        """Move the pointer exactly ``delta`` physical pixels, stopping at the edge.

        Stepping in physical pixels keeps each press to one pixel at fractional
        scales, where a logical pixel is 1.75 physical ones (UX-CAP-06).
        """
        native = self._native_position()
        if native is not None:
            # Windows keeps the pointer on a monitor; read back where it landed
            if not self._pointer.move(pixel_of(native) + delta):
                return
            landed = self._native_position()
            target = landed or step(native, delta, self._shared.screens)
            pointer = self._pointer
            self._shared.warped(target, lambda: pointer.holds(target))
        else:
            current = self._shared.pointer or self.sync_cursor()
            # Qt's rounded monitor sizes can claim a row the desktop lacks
            target = self._on_desktop(step(current, delta, self._shared.screens))
            # Native coordinates that match no monitor cannot take this target
            native_unusable = self._pointer.position() is not None
            mover = self._qt_pointer if native_unusable else self._pointer
            if not mover.move(target):
                return  # The pointer did not move: neither does the selection
            self._shared.warped(target, lambda: mover.holds(target))
        self._shared.move_to(target)

    def _on_desktop(self, physical: Point) -> Point:
        """Return the captured desktop pixel nearest to ``physical``."""
        bounds = self._frozen.bounds
        return Point(
            min(max(physical.x, bounds.left), bounds.right - 1),
            min(max(physical.y, bounds.top), bounds.bottom - 1),
        )

    def _native_position(self) -> Point | None:
        """Return the native physical pointer position if it is on a monitor.

        A position well off every monitor means the native coordinates do not
        match the monitors' (another DPI awareness), so Qt's mapping is used.
        Monitor sizes derived from Qt's rounded logical sizes can be a pixel
        short, so one pixel of slack is allowed.
        """
        native = self._pointer.position()
        if native is None or not self._shared.near_a_screen(native):
            return None
        return native

    def _enter(self) -> None:
        """Press at the pointer, or finish the press already started (UX-CAP-15).

        Works from whichever overlay has focus, wherever the pointer is.
        """
        if self._shared.touch.picked is not None:
            self.confirm()
            return
        pointer = self._shared.pointer
        if pointer is None:
            return
        if self._shared.pressed:
            self._finish(pointer, QGuiApplication.queryKeyboardModifiers())
        else:
            self._shared.press(pointer)

    @override
    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        """Update the action shown when a modifier is let go."""
        self._shared.set_modifiers(_held(event, pressed=False))
        super().keyReleaseEvent(event)

    @override
    def showEvent(self, event: QShowEvent) -> None:
        """Show guides and the window highlight at once, before any mouse move."""
        super().showEvent(event)
        self.sync_cursor()

    def sync_cursor(self) -> Point:
        """Pick up the current pointer position and held modifiers; return it."""
        self._shared.set_modifiers(QGuiApplication.queryKeyboardModifiers())
        position = self._native_position()
        if position is None:
            pos = QCursor.pos()
            logical = Point(pos.x(), pos.y())
            position = self._shared.resolve(self._shared.to_physical(logical))
        self._shared.move_to(position)
        return position

    @override
    def leaveEvent(self, event: QEvent) -> None:
        """Hide the crosshair when the cursor moves to another monitor."""
        del event
        if not self._shared.pressed and not self._shared.touch.active:
            self.sync_cursor()

    # Touch: select, adjust, confirm

    @override
    def event(self, event: QEvent) -> bool:
        """Take touches directly; the mouse events Windows adds are repeats."""
        if isinstance(event, QTouchEvent):
            self._on_touch(event)
            event.accept()
            return True
        return super().event(event)

    def _on_touch(self, event: QTouchEvent) -> None:
        """Follow the first finger down; others do nothing."""
        points = event.points()
        # As for the mouse: a key let go before the overlay opened went unseen
        self._shared.set_modifiers(event.modifiers())
        if event.type() == QEvent.Type.TouchBegin and points:
            self._finger_id = points[0].id()
        point = next((p for p in points if p.id() == self._finger_id), None)
        if event.type() == QEvent.Type.TouchCancel:
            self._finger_id = None
            self._on_bar = False
            self._bar.finger_up(QPoint(-1, -1))
            self._shared.touch.abandon()
            self._shared.changed.emit()
        elif point is None:
            return
        elif point.state() == QEventPoint.State.Pressed:
            self._finger_down(point)
        elif point.state() == QEventPoint.State.Released:
            self._finger_id = None
            self._finger_up(point)
        elif point.state() == QEventPoint.State.Updated:
            self._finger_moved(point)

    def _finger_down(self, point: QEventPoint) -> None:
        """Press a button, take hold of the selection, or start a new one."""
        self._on_bar = self._bar.finger_down(point.position().toPoint())
        touch = self._shared.touch
        if self._on_bar or touch.down:
            return
        self._hold.start()
        self._shared.begin_touch(self._geometry)
        touch.press(self._touched_at(point), self._geometry.scale, self._frozen.bounds)
        self._shared.changed.emit()

    def _finger_moved(self, point: QEventPoint) -> None:
        """Drag the selection, or slide off a button to spare it."""
        if self._on_bar:
            self._bar.finger_moved(point.position().toPoint())
        elif self.draws_areas:
            self._shared.touch.move(self._touched_at(point))
            self._shared.changed.emit()

    def _finger_up(self, point: QEventPoint) -> None:
        """Press the button, keep the area, or select what was tapped."""
        if self._on_bar:
            self._on_bar = False
            button = self._bar.finger_up(point.position().toPoint())
            if button is not None:
                QTimer.singleShot(TOUCH_SETTLE_MS, button, button.click)
            return
        at = self._touched_at(point)
        touch = self._shared.touch
        if self.draws_areas:
            tapped = touch.release(at)
        else:
            tapped = touch.is_tap(at)
            touch.abandon()
        if tapped and not self._hold.held:
            before = touch.picked
            if (
                before is not None
                and before.area is None
                and self._again(before.at, at)
            ):
                QTimer.singleShot(TOUCH_SETTLE_MS, self, self.confirm)
            else:
                touch.pick(at)
        self._more = False
        self._shared.changed.emit()

    def _again(self, before: Point, at: Point) -> bool:
        """Return True if a tap at ``at`` repeats the one at ``before``."""
        window = self._window_at(at)
        if window is not self._window_at(before):
            return False
        return window is not None or self._shared.screen_at(
            at
        ) == self._shared.screen_at(before)

    def _touched_at(self, point: QEventPoint) -> Point:
        """Return a finger's position in physical desktop pixels."""
        pos = point.globalPosition()
        return self._shared.to_physical(Point(pos.x(), pos.y()))

    def confirm(self, action: ClickAction | None = None) -> None:
        """Capture the touch selection, by default as a plain click would."""
        picked = self._shared.touch.picked
        if picked is None or self._finishing:
            return
        chosen = action if action is not None else self.action()
        if picked.area is not None:
            self.region_chosen.emit(picked.area, chosen.output)
            return
        self._shared.move_to(picked.at)
        self._choose_at(picked.at, chosen)

    def touch_buttons(self) -> list[BarAction]:
        """Return the buttons for the touch selection as it is."""
        cancel = BarAction("Cancel", self.cancelled.emit)
        picked = self._shared.touch.picked
        if picked is None:
            return [cancel]
        listed = touch_actions(self._gestures, drawn=picked.area is not None)
        if self._more:
            return [
                BarAction("Back", lambda: self._show_more(on=False)),
                *(
                    BarAction(label, lambda action=action: self.confirm(action))
                    for label, action in listed
                ),
            ]
        more = [BarAction("More", lambda: self._show_more(on=True))] if listed else []
        return [cancel, *more, BarAction("Capture", self.confirm, primary=True)]

    def _show_more(self, *, on: bool) -> None:
        """Swap the buttons for the list of other actions, or back."""
        self._more = on
        self._update_bar()

    def _shows_bar(self) -> bool:
        """Return True while the touch buttons belong on this monitor."""
        touch = self._shared.touch
        return (
            touch.active and not touch.down and self._shared.touched == self._geometry
        )

    def _update_bar(self) -> None:
        """Show the buttons beside the selection, out of the way of a finger."""
        if not self._shows_bar():
            self._bar.hide()
            self._bar_state = None
            return
        picked = self._shared.touch.picked
        state = (picked, self._more)
        if state == self._bar_state:
            return
        self._bar_state = state
        self._bar.set_actions(self.touch_buttons())
        beside = self.rect()
        if picked is not None:
            window = self._window_at(picked.at)
            area = picked.area or (window.bounds if window is not None else None)
            here = (area or self._geometry.physical).intersected(
                self._geometry.physical
            )
            if not here.is_empty:
                local = self._geometry.local_rect(here)
                beside = QRectF(
                    local.x, local.y, local.width, local.height
                ).toAlignedRect()
                if picked.area is not None:  # Leave its handles reachable
                    reach = int(HANDLE_REACH)
                    beside.adjust(-reach, -reach, reach, reach)
        self._bar.place(beside, self.rect())
        self._bar.show()
        self._bar.raise_()

    # Internals

    def _on_shared_changed(self) -> None:
        """Repaint when what this monitor shows has changed."""
        self._update_bar()
        touch = self._shared.touch
        shown = (
            self._local_cursor(),
            self.selection(),
            self._highlighted(),
            self._pointer_here() is not None,
            self._shared.area(),
            self._shared.modifiers,
            touch.active,
            touch.picked,
            touch.finger,
            touch.down,
        )
        if shown != self._shown:
            self._shown = shown
            self.update()

    def _pointer_here(self) -> Point | None:
        """Return the pointer (physical) if it is on this monitor.

        That includes a real last row or column Qt's rounding left outside it.
        """
        pointer = self._shared.pointer
        if pointer is None or self._shared.screen_at(pointer) != self._geometry:
            return None
        return pointer

    def _local_cursor(self) -> Point | None:
        """Return the pointer in local logical coordinates if it is on this monitor."""
        pointer = self._pointer_here()
        return None if pointer is None else self._geometry.to_local(pointer)

    def _highlighted(self) -> WindowTarget | None:
        """Return the window under the pointer if it reaches onto this monitor."""
        pointer = self._shared.pointer
        if pointer is None or self._shared.dragging:
            return None
        window = self._window_at(pointer)
        if window is None or not window.bounds.intersects(self._geometry.physical):
            return None
        return window

    def _window_at(self, physical: Point) -> WindowTarget | None:
        """Return the topmost window at ``physical``."""
        return next((w for w in self._windows if w.bounds.contains(physical)), None)

    def _physical(self, event: QMouseEvent) -> Point:
        """Return the event position in physical desktop pixels."""
        pos = event.globalPosition()
        moved = event.type() == QEvent.Type.MouseMove
        return self._shared.resolve(
            self._shared.to_physical(Point(pos.x(), pos.y())), history=moved
        )


def _held(event: QKeyEvent, *, pressed: bool) -> Qt.KeyboardModifier:
    """Return the modifiers held after ``event``.

    Platforms differ on whether a modifier key's own event includes its flag,
    so the key itself decides.
    """
    held = event.modifiers()
    flag = _MODIFIER_FLAGS.get(Qt.Key(event.key()))
    if flag is None:
        return held
    return held | flag if pressed else held & ~flag


def paint_panel(painter: QPainter, box: QRectF) -> None:
    """Fill ``box`` as a dark rounded panel and leave the pen set for its text."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(PANEL)
    painter.drawRoundedRect(box, PANEL_RADIUS, PANEL_RADIUS)
    painter.restore()
    painter.setPen(PANEL_TEXT)


def _size_label(area: Rect) -> str:
    """Return the size of ``area`` in physical pixels."""
    return f"{int(area.width)} × {int(area.height)}"  # noqa: RUF001
