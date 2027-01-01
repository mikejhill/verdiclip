"""Accessible Qt tab presentation with one explicit, cancellable drag owner."""

from __future__ import annotations

import math
import re
import sys
from typing import Final, NamedTuple, cast, override

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QFontMetricsF,
    QGuiApplication,
    QHideEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QStyle,
    QStyleOptionTab,
    QTabBar,
    QWidget,
)
from shiboken6 import isValid

from verdiclip.design import CONTROL_RADIUS
from verdiclip.editor.chrome import ChromeStyle
from verdiclip.editor.tab_preview import TabDragPreview
from verdiclip.platform.tab_drag import NativeTabDrag, Win32CaptureApi

CLOSE_GLYPH: Final = 20
_MIN_WIDTH: Final = 100
_MAX_WIDTH: Final = 280  # Fits an automatic file name
# The least room for a name in a full strip: the time of a capture and some more
_SHORT_NAME: Final = 96
_NAME_INSET: Final = 14
_NAME_GAP: Final = 4
_CLOSE_INSET: Final = 8
_GAP: Final = 3  # On each side of a tab, so 6 between two
_MARGIN: Final = 4  # Above and below a tab
_LINE_INSET: Final = 10  # Above and below a line between tabs
_OUTLINE_ALPHA: Final = 120
_HOVER_ALPHA: Final = 18
_OPAQUE: Final = 255
_LEVEL: Final = int((Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft).value)


# What a full strip leaves out of a name first, as most captures share it
_IMAGE_SUFFIX: Final = re.compile(r"\.(png|jpe?g|bmp|gif|tiff?|webp)$", re.IGNORECASE)
_DATE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}[ _T]+(?=\S)")
_UNSAVED: Final = " •"


class ShortName(NamedTuple):
    """A tab's name without what captures share, and where to cut it further."""

    stem: str
    mark: str
    cut: Qt.TextElideMode

    @classmethod
    def of(cls, name: str) -> ShortName:
        """Leave out the file type and a leading date, but keep the unsaved mark."""
        mark = _UNSAVED if name.endswith(_UNSAVED) else ""
        stem = _IMAGE_SUFFIX.sub("", name.removesuffix(mark)) or name
        undated = _DATE.sub("", stem)
        if undated != stem:  # Now the time comes first, which tells captures apart
            return cls(undated, mark, Qt.TextElideMode.ElideRight)
        return cls(stem, mark, Qt.TextElideMode.ElideMiddle)


class DocumentTabBar(QTabBar):
    """Present palette-aware document tabs with separate gesture ownership."""

    drag_started = Signal(str)
    drag_moved = Signal(QPoint)
    drag_released = Signal(QPoint)
    drag_cancelled = Signal()
    context_requested = Signal(int, QPoint)
    layout_changed = Signal()
    carried_over = Signal(QPoint)  # A tab from any window, in global coordinates

    def __init__(self, height: int = 30, close_target: int = 0) -> None:
        super().__init__()
        self._height = height
        self._close_target = close_target
        self._limit = _MAX_WIDTH
        if close_target:
            # Enlarges what a finger can hit, not the cross
            inset = (close_target - CLOSE_GLYPH) // 2
            self.setStyleSheet(f"QTabBar::close-button {{ padding: {inset}px; }}")
        self.setAccessibleName("Capture tabs")
        self.setExpanding(False)
        self.setUsesScrollButtons(False)  # `TabStrip` scrolls the whole bar
        self.setDrawBase(False)
        self.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.setTabsClosable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMouseTracking(True)
        self._pressed = -1
        self._origin = QPoint()
        self._dragging = False
        self._insertion = -1
        self._preview: TabDragPreview | None = None
        self._driver = (
            NativeTabDrag(self, Win32CaptureApi())
            if sys.platform == "win32" and QGuiApplication.platformName() == "windows"
            else None
        )

    def insertion_at(self, global_position: QPoint) -> int:
        """Return an insertion slot in current visual order."""
        local = self.mapFromGlobal(global_position)
        for index in range(self.count()):
            if local.x() < self.tabRect(index).center().x():
                return index
        return self.count()

    def show_insertion(self, index: int = -1) -> None:
        """Show an indicator without modifying document/tab ownership."""
        self._insertion = index
        self.update()

    @property
    def awaits_drop(self) -> bool:
        """True while the place for a carried tab is marked."""
        return self._insertion >= 0

    def carry_over(self, position: QPoint) -> None:
        """Mark where a tab carried to ``position`` would land."""
        self.show_insertion(self.insertion_at(position))
        self.carried_over.emit(position)

    def moved(self, position: QPoint) -> None:
        """Receive normalized driver movement in Qt global coordinates."""
        if self._dragging:
            if self._preview is not None:
                try:
                    self._preview.follow(position)
                except (MemoryError, RuntimeError):
                    self.cancel_drag()
                    return
            if self._gesture_live():
                self.drag_moved.emit(position)

    def released(self, position: QPoint) -> None:
        """Finish once; the driver has already released its input lease."""
        if self._dragging:
            self._dragging = False
            self._pressed = -1
            self._clear_preview()
            self.drag_released.emit(position)

    def cancelled(self) -> None:
        """Clear a preview without closing any popup, page or window."""
        if self._dragging:
            self._dragging = False
            self._pressed = -1
            self._clear_preview()
            self.drag_cancelled.emit()

    def cancel_drag(self) -> None:
        """Yield input non-destructively, including before screenshot capture."""
        if self._driver is not None:
            self._driver.cancel()
        self.cancelled()

    def _clear_preview(self) -> None:
        preview, self._preview = self._preview, None
        if preview is not None and isValid(preview):
            preview.hide()
            preview.deleteLater()

    def _make_preview(self) -> bool:
        try:
            rect = self.tabRect(self._pressed)
            pixmap = self.grab(rect)
            if pixmap.isNull() or not self._gesture_live():
                return False
            preview = TabDragPreview(self, pixmap, self._origin - rect.topLeft())
            if not self._gesture_live():
                preview.deleteLater()
                return False
            self._preview = preview
        except (MemoryError, RuntimeError):
            return False
        return True

    def _gesture_live(self) -> bool:
        return self._dragging and self._pressed >= 0

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Arm a body press; standard Qt owns close buttons and middle clicks."""
        super().mousePressEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = self.tabAt(event.position().toPoint())
            self._origin = event.position().toPoint()
        elif event.button() == Qt.MouseButton.RightButton:
            self.cancel_drag()
            index = self.tabAt(event.position().toPoint())
            if index >= 0:
                self.context_requested.emit(index, event.globalPosition().toPoint())

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Begin one gesture after the system drag-distance threshold."""
        if self._dragging:
            self.moved(event.globalPosition().toPoint())
            return
        if self._pressed < 0 or not event.buttons() & Qt.MouseButton.LeftButton:
            super().mouseMoveEvent(event)
            return
        if (
            event.position().toPoint() - self._origin
        ).manhattanLength() < QApplication.startDragDistance():
            return
        identifier = self.tabData(self._pressed)
        if not isinstance(identifier, str):
            return
        self._dragging = True
        if self._driver is not None and not self._driver.begin(
            int(self.window().winId())
        ):
            self.cancelled()
            return
        if not self._make_preview():
            self.cancel_drag()
            return
        self.drag_started.emit(identifier)
        self.moved(event.globalPosition().toPoint())

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        """A hidden source cannot leave a carried tab or input lease behind."""
        self.cancel_drag()
        super().hideEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Use Qt release only on non-native platforms used by widget tests."""
        if self._dragging and self._driver is None:
            self.released(event.globalPosition().toPoint())
        self._pressed = -1
        super().mouseReleaseEvent(event)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Escape cancels tab movement before reaching document shortcuts."""
        if event.key() == Qt.Key.Key_Escape and self._dragging:
            self.cancel_drag()
            return
        super().keyPressEvent(event)

    @override
    def changeEvent(self, event: QEvent) -> None:
        """A disabled strip cannot retain an input lease."""
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled():
            self.cancel_drag()
        super().changeEvent(event)

    @override
    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        """Expose tab actions through the keyboard context-menu key."""
        if (
            event.reason() == QContextMenuEvent.Reason.Keyboard
            and self.currentIndex() >= 0
        ):
            self.context_requested.emit(
                self.currentIndex(),
                self.mapToGlobal(self.tabRect(self.currentIndex()).center()),
            )
            event.accept()
            return
        super().contextMenuEvent(event)

    # Width

    def length(self) -> int:
        """Return the width of all tabs together."""
        return sum(self.tabSizeHint(index).width() for index in range(self.count()))

    def limit_for(self, room: int) -> int:
        """Return how wide tabs may be for all to fit in ``room``.

        It is never so narrow that names can't be told apart, so they may still
        not fit.
        """
        widths = sorted(
            min(_MAX_WIDTH, self._width_for(self.tabText(index)))
            for index in range(self.count())
        )
        least = _NAME_INSET + _SHORT_NAME + self._close_room()
        for index, width in enumerate(widths):
            share = room // (len(widths) - index)
            if width > share:
                return max(least, share)
            room -= width
        return _MAX_WIDTH

    def set_limit(self, limit: int) -> None:
        """Let no tab be wider than ``limit``."""
        if limit != self._limit:
            self._limit = limit
            self.setExpanding(False)  # Has Qt measure the tabs again

    @override
    def tabLayoutChange(self) -> None:
        """Tell the strip that holds the bar."""
        super().tabLayoutChange()
        self.layout_changed.emit()

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        """Leave the wheel to the strip, rather than switch tabs with it."""
        event.ignore()

    @override
    def minimumTabSizeHint(self, index: int) -> QSize:
        """Keep Qt from narrowing tabs its own way."""
        return self.tabSizeHint(index)

    @override
    def tabSizeHint(self, index: int) -> QSize:
        """Return a tab as wide as its name and close button need, within limits."""
        width = self._width_for(self.tabText(index))
        if width > self._limit:
            short = ShortName.of(self.tabText(index))
            width = min(self._limit, self._width_for(short.stem + short.mark))
        return QSize(width, max(self._height, super().tabSizeHint(index).height()))

    def _width_for(self, name: str) -> int:
        """Return the width a tab needs to show all of ``name``."""
        # Names are fractions of a pixel wide. The pixel to spare covers a move to
        # a display whose scale rounds them differently.
        measured = QFontMetricsF(self.font(), self)
        room = math.ceil(measured.horizontalAdvance(name)) + 1
        return max(_MIN_WIDTH, _NAME_INSET + room + self._close_room())

    def _close_room(self) -> int:
        """Return the width kept after a tab's name for its close button."""
        return _NAME_GAP + (self._close_target or CLOSE_GLYPH) + _CLOSE_INSET

    @override
    def tabInserted(self, index: int) -> None:
        """Give the close button its target size."""
        super().tabInserted(index)
        if not self._close_target:
            return
        for side in (self.ButtonPosition.LeftSide, self.ButtonPosition.RightSide):
            button = cast(QWidget | None, self.tabButton(index, side))
            if button is not None:
                button.setFixedSize(self._close_target, self._close_target)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the tabs, then where a dragged one would land."""
        del event
        self._place_close_buttons()
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            chrome = ChromeStyle(self.palette())
            for index in range(self.count()):
                self._paint_tab(painter, index, chrome)
                if index and self.currentIndex() not in {index - 1, index}:
                    self._paint_line(painter, index, chrome)
            if self._insertion >= 0 and self.count():
                rectangle = self.tabRect(min(self._insertion, self.count() - 1))
                x = (
                    rectangle.left()
                    if self._insertion < self.count()
                    else rectangle.right()
                )
                painter.setPen(QPen(self.palette().highlight().color(), 3))
                painter.drawLine(x, 3, x, self.height() - 3)
        finally:
            painter.end()

    def _place_close_buttons(self) -> None:
        """Center the close buttons on the capitals of the names beside them.

        Qt puts them back on every layout change and scroll, which it doesn't
        announce but always follows with a paint.
        """
        metrics = self.fontMetrics()
        capitals = metrics.ascent() - (metrics.capHeight() + metrics.height()) / 2
        for index in range(self.count()):
            button = cast(
                QWidget | None, self.tabButton(index, self.ButtonPosition.RightSide)
            )
            if button is None:
                continue
            rect = self.tabRect(index)
            center = rect.height() / 2 + capitals
            top = min(
                round(center - button.height() / 2), rect.height() - button.height()
            )
            spot = QPoint(
                rect.right() + 1 - _CLOSE_INSET - button.width(), rect.top() + top
            )
            if button.pos() != spot:
                button.move(spot)

    def _paint_line(self, painter: QPainter, index: int, chrome: ChromeStyle) -> None:
        """Set a tab off from the one before it; the current one's box does both."""
        rect = QRectF(self.tabRect(index)).adjusted(0, _LINE_INSET, 0, -_LINE_INSET)
        line = _snapped(painter, rect)
        line.setWidth(_hairline(painter))
        painter.fillRect(line, chrome.area_line)

    def _paint_tab(self, painter: QPainter, index: int, chrome: ChromeStyle) -> None:
        """Draw one tab; the current one is a tinted, outlined box."""
        option = QStyleOptionTab()
        self.initStyleOption(option, index)
        current = index == self.currentIndex()
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        rect = self.tabRect(index)
        box = _snapped(painter, QRectF(rect).adjusted(_GAP, _MARGIN, -_GAP, -_MARGIN))
        palette = self.palette()
        painter.setPen(Qt.PenStyle.NoPen)
        if current:
            outline = QColor(chrome.accent)
            if not self._in_contrast_theme:
                outline.setAlpha(_OUTLINE_ALPHA)
            painter.setBrush(chrome.chosen)
            painter.drawRoundedRect(box, CONTROL_RADIUS, CONTROL_RADIUS)
            # Stroked apart from the fill, which would end halfway under the line
            line = _hairline(painter)
            half = line / 2
            painter.setPen(QPen(outline, line))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(
                box.adjusted(half, half, -half, -half),
                CONTROL_RADIUS - half,
                CONTROL_RADIUS - half,
            )
        elif hovered:
            wash = palette.windowText().color()
            wash.setAlpha(_HOVER_ALPHA)
            painter.setBrush(wash)
            painter.drawRoundedRect(box, CONTROL_RADIUS, CONTROL_RADIUS)
        painter.setPen(
            self._name_ink(lit=current or hovered)
            if enabled
            else palette.color(
                QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText
            )
        )
        room = rect.adjusted(_NAME_INSET, 0, -self._close_room(), 0)
        painter.drawText(room, _LEVEL, self.shown_name(index, room.width()))
        if current and self.hasFocus():
            painter.setPen(QPen(palette.windowText().color(), 1, Qt.PenStyle.DotLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(2.5, 2.5, -2.5, -2.5), 3.5, 3.5)

    def shown_name(self, index: int, room: float) -> str:
        """Return the name of a tab as it fits in ``room``.

        A short name leaves out what captures share before it is cut, so those
        side by side still differ.
        """
        name = self.tabText(index)
        metrics = QFontMetricsF(self.font(), self)
        if metrics.horizontalAdvance(name) <= room:
            return name
        short = ShortName.of(name)
        room -= metrics.horizontalAdvance(short.mark)
        return metrics.elidedText(short.stem, short.cut, room) + short.mark

    @property
    def _in_contrast_theme(self) -> bool:
        """True for a palette without a muted color: Qt fades the text instead."""
        return self.palette().placeholderText().color().alpha() < _OPAQUE

    def _name_ink(self, *, lit: bool) -> QColor:
        """Return the color of a tab's name: muted unless ``lit``."""
        if lit or self._in_contrast_theme:
            return self.palette().windowText().color()
        return self.palette().placeholderText().color()


def _hairline(painter: QPainter) -> float:
    """Return a width near one logical pixel that fills whole screen pixels."""
    scale = painter.deviceTransform().m11()
    return max(1, math.floor(scale)) / scale


def _snapped(painter: QPainter, rect: QRectF) -> QRectF:
    """Return ``rect`` with its edges moved onto whole screen pixels.

    At 125% or 150% scale they fall between pixels, which blurs them.
    """
    onto_screen = painter.deviceTransform()
    spot = onto_screen.mapRect(rect)
    edges = QRectF(
        QPointF(round(spot.left()), round(spot.top())),
        QPointF(round(spot.right()), round(spot.bottom())),
    )
    back, _ = onto_screen.inverted()
    return back.mapRect(edges)
