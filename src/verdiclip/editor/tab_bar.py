"""Accessible Qt tab presentation with one explicit, cancellable drag owner."""

from __future__ import annotations

import math
import sys
from typing import Final, cast, override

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
    QRegion,
)
from PySide6.QtWidgets import (
    QApplication,
    QStyle,
    QStyleOptionTab,
    QTabBar,
    QToolButton,
    QWidget,
)
from shiboken6 import isValid

from verdiclip.design import CONTROL_RADIUS
from verdiclip.editor.chrome import ChromeStyle
from verdiclip.editor.tab_preview import TabDragPreview
from verdiclip.platform.tab_drag import NativeTabDrag, Win32CaptureApi

CLOSE_GLYPH: Final = 20
_MIN_WIDTH: Final = 100
_MAX_WIDTH: Final = 260  # Fits an automatic file name
_NAME_INSET: Final = 14
_NAME_GAP: Final = 4
_CLOSE_INSET: Final = 8
_GAP: Final = 3  # On each side of a tab, so 6 between two
_MARGIN: Final = 4  # Above and below a tab
_OUTLINE_ALPHA: Final = 120
_HOVER_ALPHA: Final = 18
_OPAQUE: Final = 255
_LEVEL: Final = int((Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft).value)


class DocumentTabBar(QTabBar):
    """Present palette-aware document tabs with separate gesture ownership."""

    drag_started = Signal(str)
    drag_moved = Signal(QPoint)
    drag_released = Signal(QPoint)
    drag_cancelled = Signal()
    context_requested = Signal(int, QPoint)

    def __init__(self, height: int = 30, close_target: int = 0) -> None:
        super().__init__()
        self._height = height
        self._close_target = close_target
        if close_target:
            # Enlarges what a finger can hit, not the cross
            inset = (close_target - CLOSE_GLYPH) // 2
            self.setStyleSheet(f"QTabBar::close-button {{ padding: {inset}px; }}")
        self.setAccessibleName("Capture tabs")
        self.setExpanding(False)
        self.setUsesScrollButtons(True)
        for button in self.findChildren(QToolButton):
            # Overflow arrows sit on top of the strip; an opaque face keeps
            # labels scrolled beneath them from showing through (#120).
            button.setAutoFillBackground(True)
            button.setBackgroundRole(QPalette.ColorRole.Window)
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

    def label_region(self) -> QRegion:
        """Return the strip area tabs may paint: everything but overflow arrows."""
        region = QRegion(self.rect())
        for button in self.findChildren(QToolButton):
            if button.isVisible():
                region -= QRegion(button.geometry())
        return region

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

    @override
    def tabSizeHint(self, index: int) -> QSize:
        """Return a tab as wide as its name and close button need, within limits."""
        # Names are fractions of a pixel wide. The pixel to spare covers a move to
        # a display whose scale rounds them differently.
        measured = QFontMetricsF(self.font(), self)
        name = math.ceil(measured.horizontalAdvance(self.tabText(index))) + 1
        width = _NAME_INSET + name + self._close_room()
        return QSize(
            min(_MAX_WIDTH, max(_MIN_WIDTH, width)),
            max(self._height, super().tabSizeHint(index).height()),
        )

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
            painter.setClipRegion(self.label_region())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            chrome = ChromeStyle(self.palette())
            for index in range(self.count()):
                self._paint_tab(painter, index, chrome)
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
        name = QFontMetricsF(self.font(), self).elidedText(
            self.tabText(index), self.elideMode(), room.width()
        )
        painter.drawText(room, _LEVEL, name)
        if current and self.hasFocus():
            painter.setPen(QPen(palette.windowText().color(), 1, Qt.PenStyle.DotLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(2.5, 2.5, -2.5, -2.5), 3.5, 3.5)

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
