"""The editor's title bar: app icon, document tabs, and window buttons."""

from __future__ import annotations

from enum import Enum, auto
from typing import Final, override

from PySide6.QtCore import QEvent, QLineF, QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QEnterEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QWidget,
)

from verdiclip.editor.tab_bar import DocumentTabBar
from verdiclip.platform.title_frame import FrameArea

BUTTON_WIDTH: Final = 46  # As Windows' own
ICON_SIZE: Final = 16
ICON_ROOM: Final = 36  # Lines the icon up with the first menu's name
# Always left empty beside the tabs, however many there are, to drag the window by
DRAG_ROOM: Final = 48
# How far down the window's top edge resizes it: less over a tab, which has only
# this much room above it
EDGE: Final = 6
TAB_EDGE: Final = 4
CORNER: Final = 12
_GLYPH: Final = 10.0
_HOVER_ALPHA: Final = 0.10
_PRESSED_ALPHA: Final = 0.16
# The red Windows uses for every close button, in both themes
_CLOSE: Final = QColor(196, 43, 28)
_ON_CLOSE: Final = QColor(255, 255, 255)
_CLOSE_PRESSED_ALPHA: Final = 0.85


class WindowCommand(Enum):
    """What a window button does."""

    MINIMIZE = auto()
    MAXIMIZE = auto()
    CLOSE = auto()


class WindowButton(QAbstractButton):
    """A minimize, maximize, or close button, drawn as Windows draws its own."""

    def __init__(self, command: WindowCommand, name: str) -> None:
        super().__init__()
        self._command = command
        self._native_hover = False
        self._native_press = False
        self._restores = False
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # Alt+Space is the keyboard's way
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.name_as(name)

    def name_as(self, name: str) -> None:
        """Say what the button does, to everyone."""
        self.setToolTip(name)
        self.setAccessibleName(name)

    @property
    def restores(self) -> bool:
        """True when the maximize button would restore the window instead."""
        return self._restores

    def set_restores(self, *, restores: bool) -> None:
        """Turn the maximize button into a restore button, or back."""
        self._restores = restores
        self.name_as("Restore" if restores else "Maximize")
        self.update()

    def set_native_state(self, *, hovered: bool, pressed: bool) -> None:
        """Show a pointer that only Windows sees, as over the maximize button."""
        if (hovered, pressed) != (self._native_hover, self._native_press):
            self._native_hover, self._native_press = hovered, pressed
            self.update()

    @property
    def lit(self) -> bool:
        """True while the pointer is over the button."""
        return self._native_hover or self.underMouse()

    @override
    def sizeHint(self) -> QSize:
        """Return the size of Windows' own button."""
        return QSize(BUTTON_WIDTH, 32)

    @override
    def enterEvent(self, event: QEnterEvent) -> None:
        """Light up under the pointer."""
        super().enterEvent(event)
        self.update()

    @override
    def leaveEvent(self, event: QEvent) -> None:
        """Go quiet again."""
        super().leaveEvent(event)
        self.update()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the wash under the pointer, then the glyph."""
        del event
        painter = QPainter(self)
        ink = _title_ink(self)
        pressed = self._native_press or self.isDown()
        if self.lit or pressed:
            ink = self.palette().windowText().color()
            wash = QColor(ink)
            wash.setAlphaF(_PRESSED_ALPHA if pressed else _HOVER_ALPHA)
            if self._command is WindowCommand.CLOSE:
                wash, ink = QColor(_CLOSE), _ON_CLOSE
                wash.setAlphaF(_CLOSE_PRESSED_ALPHA if pressed else 1)
            painter.fillRect(self.rect(), wash)
        self._draw_glyph(painter, ink)
        painter.end()

    def _draw_glyph(self, painter: QPainter, ink: QColor) -> None:
        """Draw the glyph with its edges on whole screen pixels."""
        scale = painter.deviceTransform().m11()
        pixel = 1 / scale
        width = max(1, int(scale)) * pixel
        side = round(_GLYPH * scale) * pixel
        corner = QPointF(
            round((self.width() - side) / 2 * scale) * pixel,
            round((self.height() - side) / 2 * scale) * pixel,
        )
        half = width / 2
        box = QRectF(corner, corner + QPointF(side, side)).adjusted(
            half, half, -half, -half
        )
        painter.setPen(QPen(ink, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        if self._command is WindowCommand.MINIMIZE:
            level = corner.y() + round(side / 2 * scale) * pixel + half
            painter.drawLine(QLineF(corner.x(), level, corner.x() + side, level))
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._command is WindowCommand.CLOSE:
            painter.drawLine(QLineF(box.topLeft(), box.bottomRight()))
            painter.drawLine(QLineF(box.topRight(), box.bottomLeft()))
            return
        if not self._restores:
            painter.drawRoundedRect(box, 1.5, 1.5)
            return
        step = round(2 * scale) * pixel
        painter.drawRoundedRect(box.adjusted(0, step, -step, 0), 1.5, 1.5)
        # The window behind shows only past the one in front
        painter.drawPolyline(
            [
                QPointF(box.left() + step, box.top()),
                QPointF(box.right() - step / 2, box.top()),
                QPointF(box.right(), box.top() + step / 2),
                QPointF(box.right(), box.bottom() - step),
            ]
        )


class WindowIcon(QWidget):
    """The window's icon, drawn sharp at any display scale."""

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the icon in the middle."""
        del event
        box = QRect(0, 0, ICON_SIZE, ICON_SIZE)
        box.moveCenter(self.rect().center())
        painter = QPainter(self)
        self.window().windowIcon().paint(painter, box)
        painter.end()


def _title_ink(widget: QWidget) -> QColor:
    """Return the title bar's ink, muted while another window is active."""
    palette = widget.palette()
    if widget.isActiveWindow():
        return palette.windowText().color()
    return palette.placeholderText().color()


class TitleBar(QWidget):
    """Hold the document tabs where a title would repeat the current one's name.

    Windows moves the window by the empty parts; `TitleFrame` asks `area_at`
    which those are.
    """

    def __init__(self, tabs: DocumentTabBar, height: int) -> None:
        super().__init__()
        self._tabs = tabs
        self._icon = WindowIcon()
        self._icon.setFixedWidth(ICON_ROOM)
        self._title = QLabel()
        self._minimize = WindowButton(WindowCommand.MINIMIZE, "Minimize")
        self._maximize = WindowButton(WindowCommand.MAXIMIZE, "Maximize")
        self._close = WindowButton(WindowCommand.CLOSE, "Close")
        self._minimize.clicked.connect(lambda: self.window().showMinimized())
        self._maximize.clicked.connect(self.toggle_maximized)
        self._close.clicked.connect(lambda: self.window().close())
        self.setFixedHeight(height)
        tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._icon)
        row.addWidget(tabs, 1)
        row.addWidget(self._title, 1)
        row.addSpacing(DRAG_ROOM)
        for button in self.buttons:
            row.addWidget(button)
        self.show_title("")

    @property
    def buttons(self) -> tuple[WindowButton, WindowButton, WindowButton]:
        """Return the minimize, maximize, and close buttons."""
        return self._minimize, self._maximize, self._close

    @property
    def title(self) -> str:
        """Return the words shown in place of tabs, if any."""
        return self._title.text()

    def show_title(self, text: str) -> None:
        """Show ``text`` in a window without tabs, or the tabs if it is empty."""
        self._title.setText(text)
        self._title.setVisible(bool(text))
        self._tabs.setVisible(not text)

    def refresh(self) -> None:
        """Follow the window's icon, colors, activation, and maximized state."""
        self._icon.update()
        maximized = self.window().isMaximized()
        if maximized is not self._maximize.restores:
            self._maximize.set_restores(restores=maximized)
        palette = self._title.palette()
        palette.setColor(self._title.foregroundRole(), _title_ink(self))
        self._title.setPalette(palette)
        for button in self.buttons:
            button.update()

    def toggle_maximized(self) -> None:
        """Maximize the window, or restore it."""
        window = self.window()
        if window.isMaximized():
            window.showNormal()
        else:
            window.showMaximized()

    def show_maximize_state(self, *, hovered: bool, pressed: bool) -> None:
        """Light the maximize button, whose pointer events Windows keeps."""
        self._maximize.set_native_state(hovered=hovered, pressed=pressed)

    def area_at(self, spot: QPoint) -> FrameArea:
        """Return what Windows should take ``spot``, in this bar, to be."""
        if not self.rect().contains(spot):
            return FrameArea.CONTENT
        if self._maximize.geometry().contains(spot):
            return FrameArea.MAXIMIZE
        child = self.childAt(spot)
        if child in {self._minimize, self._close}:
            return FrameArea.CONTENT
        in_strip = child is not None and (
            child is self._tabs or self._tabs.isAncestorOf(child)
        )
        on_tab = in_strip and (
            child is not self._tabs
            or self._tabs.tabAt(self._tabs.mapFrom(self, spot)) >= 0
        )
        if not self.window().isMaximized() and spot.y() < (
            TAB_EDGE if on_tab else EDGE
        ):
            return FrameArea.TOP_LEFT if spot.x() < CORNER else FrameArea.TOP
        if on_tab:
            return FrameArea.CONTENT
        return FrameArea.MENU if child is self._icon else FrameArea.DRAG
