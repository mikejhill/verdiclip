"""A tab widget whose tabs are a sidebar: icon and name, one under another."""

from __future__ import annotations

from typing import Final, override

from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QKeyEvent, QPainter, QPaintEvent, QPalette
from PySide6.QtWidgets import QTabBar, QTabWidget, QWidget

from verdiclip.editor.icons import IconFactory

ROW: Final = QSize(168, 40)
ICON_PX: Final = 20
_INSET: Final = 4
_PAD: Final = 12
_TINT_ALPHA: Final = 36
_HOVER_ALPHA: Final = 18
_KEYS: Final = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}


class SidebarTabBar(QTabBar):
    """Rows with level text; Qt would turn the labels of side tabs on edge."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._glyphs: list[str] = []
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMouseTracking(True)
        self.setDrawBase(False)

    def add_glyph(self, name: str) -> None:
        """Set the icon of the next tab, by ``IconFactory`` action name."""
        self._glyphs.append(name)

    @override
    def tabSizeHint(self, index: int) -> QSize:
        """Return one row's size, wider for a long name or large font."""
        text = self.fontMetrics().horizontalAdvance(self.tabText(index))
        width = text + ICON_PX + 4 * _PAD
        return QSize(max(ROW.width(), width), ROW.height())

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Up and Down move along the rows, as they are laid out."""
        step = _KEYS.get(Qt.Key(event.key()))
        if step is None:
            super().keyPressEvent(event)
            return
        self.setCurrentIndex(max(0, min(self.count() - 1, self.currentIndex() + step)))

    @override
    def event(self, event: QEvent) -> bool:
        """Repaint as the pointer moves between rows."""
        if event.type() in (QEvent.Type.HoverMove, QEvent.Type.HoverLeave):
            self.update()
        return super().event(event)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw each row, tinting the current one and the one pointed at."""
        del event
        palette = self.palette()
        accent = palette.color(QPalette.ColorRole.Highlight)
        ink = palette.color(QPalette.ColorRole.WindowText)
        pointed = self.tabAt(self.mapFromGlobal(self.cursor().pos()))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        try:
            for index in range(self.count()):
                current = index == self.currentIndex()
                row = self.tabRect(index).adjusted(_INSET, 2, -_INSET, -2)
                self._paint_row(painter, index, row, current=current)
                if current or index == pointed:
                    fill = accent if current else ink
                    fill.setAlpha(_TINT_ALPHA if current else _HOVER_ALPHA)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(fill)
                    painter.drawRoundedRect(row, 6, 6)
                if current and self.hasFocus():
                    painter.setPen(palette.color(QPalette.ColorRole.Highlight))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(row, 6, 6)
        finally:
            painter.end()

    def _paint_row(
        self, painter: QPainter, index: int, row: QRect, *, current: bool
    ) -> None:
        """Draw the icon and name of tab ``index``."""
        role = (
            QPalette.ColorRole.Highlight if current else QPalette.ColorRole.WindowText
        )
        ink = self.palette().color(role)
        icon = QRect(row.left() + _PAD, 0, ICON_PX, ICON_PX)
        icon.moveTop(row.center().y() - ICON_PX // 2 + 1)
        if index < len(self._glyphs):
            IconFactory(ink).action(self._glyphs[index]).paint(painter, icon)
        font = self.font()
        font.setWeight(font.Weight.DemiBold if current else font.Weight.Normal)
        painter.setFont(font)
        painter.setPen(ink)
        painter.drawText(
            row.adjusted(_PAD + ICON_PX + 10, 0, -_INSET, 0),
            int((Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft).value),
            self.tabText(index),
        )


class SidebarTabs(QTabWidget):
    """Pages chosen from a sidebar on the left."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bar = SidebarTabBar(self)
        self.setTabBar(self._bar)
        self.setTabPosition(QTabWidget.TabPosition.West)
        self.setDocumentMode(True)  # No frame around the page

    def add_page(self, page: QWidget, title: str, glyph: str) -> None:
        """Add ``page``, listed as ``title`` beside the icon ``glyph``."""
        self._bar.add_glyph(glyph)
        self.addTab(page, title)
