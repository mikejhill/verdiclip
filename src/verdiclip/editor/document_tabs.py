"""Document pages and the tab strip that chooses between them.

Like a QTabWidget, except that the strip is free to sit in the title bar.
"""

from __future__ import annotations

from typing import override

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QStackedWidget, QWidget

from verdiclip.editor.tab_bar import DocumentTabBar


class DocumentTabs(QStackedWidget):
    """Keep one page per tab of ``bar``, in the same order."""

    tab_changed = Signal(int)

    def __init__(self, bar: DocumentTabBar, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bar = bar
        bar.currentChanged.connect(self._show_tab)
        bar.tabMoved.connect(self._move_page)

    def insert_tab(self, index: int, page: QWidget, label: str) -> int:
        """Add ``page`` and its tab, and return where they went."""
        # The page goes first, so the strip never announces a tab without one
        return self._bar.insertTab(self.insertWidget(index, page), label)

    def remove_tab(self, index: int) -> None:
        """Remove a tab and let go of its page, without deleting it."""
        page = self.widget(index)
        if page is not None:
            self.removeWidget(page)
        self._bar.removeTab(index)

    @override
    def setCurrentWidget(self, widget: QWidget) -> None:
        """Select the tab of ``widget``."""
        self._bar.setCurrentIndex(self.indexOf(widget))

    def _show_tab(self, index: int) -> None:
        if 0 <= index < self.count():
            self.setCurrentIndex(index)
            self.tab_changed.emit(index)

    def _move_page(self, origin: int, destination: int) -> None:
        """Follow a moved tab; the strip announces a new current one itself."""
        page = self.widget(origin)
        if page is None:
            return
        with QSignalBlocker(self):
            self.removeWidget(page)
            self.insertWidget(destination, page)
            self.setCurrentIndex(self._bar.currentIndex())
