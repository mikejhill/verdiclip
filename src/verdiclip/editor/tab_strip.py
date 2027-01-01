"""The room for the document tabs, which shrink first and then scroll.

Qt's own overflow moves one tab per click of two arrows, and can't be styled.
"""

from __future__ import annotations

from typing import Final, override

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QMenu, QSizePolicy, QToolButton, QWidget

from verdiclip.editor.tab_bar import DocumentTabBar

FADE: Final = 24  # Where tabs run on past an end
LIST_TIP: Final = "All open images"
_LIST_GAP: Final = 4
_NOTCH: Final = 120  # What a mouse wheel reports for one step
_NOTCH_PIXELS: Final = 90
# While a tab is carried near an end
_CARRY_ZONE: Final = 32
_CARRY_STEP: Final = 8
_CARRY_MS: Final = 16


class _Fades(QWidget):
    """Fade the tabs out at each end that hides more of them."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.left = False
        self.right = False

    def show_ends(self, *, left: bool, right: bool) -> None:
        """Choose which ends fade."""
        if (left, right) != (self.left, self.right):
            self.left, self.right = left, right
            self.update()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the title bar's color over the ends, ever fainter."""
        del event
        solid = self.palette().window().color()
        clear = QColor(solid)
        clear.setAlpha(0)
        painter = QPainter(self)
        for shown, edge, inner in (
            (self.left, 0, FADE),
            (self.right, self.width(), self.width() - FADE),
        ):
            if shown:
                fade = QLinearGradient(edge, 0, inner, 0)
                fade.setColorAt(0, solid)
                fade.setColorAt(1, clear)
                painter.fillRect(min(edge, inner), 0, FADE, self.height(), fade)
        painter.end()


class TabStrip(QWidget):
    """Show as much of a tab bar as fits, and the way to the rest.

    Tabs that don't fit get narrower together, the widest first, for as long as
    their names stay readable. After that the wheel scrolls them, and a button
    lists them all.
    """

    def __init__(self, bar: DocumentTabBar) -> None:
        super().__init__()
        self._bar = bar
        self._offset = 0
        self._arranging = False
        self._carried = QPoint()
        self._view = QWidget(self)
        bar.setParent(self._view)
        self._fades = _Fades(self._view)
        self.list_button = QToolButton(self)
        self.list_button.setToolTip(LIST_TIP)
        self.list_button.setAccessibleName(LIST_TIP)
        self.list_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.list_button)
        menu.aboutToShow.connect(self._fill_list)
        self.list_button.setMenu(menu)
        self.list_button.hide()
        self._carry = QTimer(self)
        self._carry.setInterval(_CARRY_MS)
        self._carry.timeout.connect(self._carry_on)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        bar.layout_changed.connect(self._arrange)
        bar.currentChanged.connect(self._arrange)
        bar.carried_over.connect(self._follow_carried)

    @property
    def offset(self) -> int:
        """Return how far the tabs are scrolled."""
        return self._offset

    @property
    def furthest(self) -> int:
        """Return how far the tabs can be scrolled."""
        return max(0, self._bar.width() - self._view.width())

    def set_look(self, icon: QIcon, sheet: str, size: QSize) -> None:
        """Dress the list button (called on theme changes)."""
        self.list_button.setIcon(icon)
        self.list_button.setIconSize(size)
        self.list_button.setStyleSheet(sheet)
        self._arrange()

    def scroll_to(self, offset: int) -> None:
        """Scroll the tabs to ``offset``, or as near as they go."""
        self._offset = max(0, min(offset, self.furthest))
        self._bar.move(-self._offset, self._bar.y())
        self._fades.show_ends(left=self._offset > 0, right=self._offset < self.furthest)

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        """Fit the tabs to the new room."""
        super().resizeEvent(event)
        self._arrange()

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        """Scroll along the strip, whichever way the wheel turns."""
        fine, turned = event.pixelDelta(), event.angleDelta()
        if not fine.isNull():
            by = fine.x() if abs(fine.x()) > abs(fine.y()) else fine.y()
        else:
            notches = turned.x() if abs(turned.x()) > abs(turned.y()) else turned.y()
            by = round(notches / _NOTCH * _NOTCH_PIXELS)
        self.scroll_to(self._offset - by)
        event.accept()

    def _arrange(self) -> None:
        """Choose how wide tabs may be, then show the current one."""
        if self._arranging:
            return
        self._arranging = True
        try:
            room = self.width()
            limit = self._bar.limit_for(room)
            self._bar.set_limit(limit)
            overflows = self._bar.length() > room
            if overflows:
                size = self.list_button.sizeHint()
                room = max(0, room - size.width() - 2 * _LIST_GAP)
                self.list_button.setGeometry(
                    room + _LIST_GAP,
                    (self.height() - size.height()) // 2,
                    size.width(),
                    size.height(),
                )
            self.list_button.setVisible(overflows)
            self._view.setGeometry(0, 0, room, self.height())
            self._fades.setGeometry(self._view.rect())
            self._fades.raise_()
            tall = self._bar.sizeHint().height()
            top = (self.height() - tall) // 2
            # As wide as the strip at least, so a tab can be dropped past the last
            self._bar.setGeometry(
                -self._offset, top, max(room, self._bar.length()), tall
            )
            self._show_current()
        finally:
            self._arranging = False

    def _show_current(self) -> None:
        """Scroll no further than it takes to see the whole current tab."""
        tab = self._bar.tabRect(self._bar.currentIndex())
        offset = min(self._offset, tab.left() - FADE)
        self.scroll_to(max(offset, tab.right() + 1 + FADE - self._view.width()))

    def _fill_list(self) -> None:
        """List every tab by its whole name."""
        menu = self.list_button.menu()
        menu.clear()
        for index in range(self._bar.count()):
            name = self._bar.tabText(index).replace("&", "&&")
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(index == self._bar.currentIndex())
            action.triggered.connect(lambda _=False, i=index: self._choose(i))

    def _choose(self, index: int) -> None:
        """Show a tab, which may be the current one scrolled out of view."""
        self._bar.setCurrentIndex(index)
        self._show_current()

    def _follow_carried(self, position: QPoint) -> None:
        """Keep scrolling while a tab is carried near an end."""
        self._carried = position
        if self._carry_direction() and not self._carry.isActive():
            self._carry.start()

    def _carry_direction(self) -> int:
        """Return -1 or 1 for the end a tab is carried to, or 0 for neither."""
        spot = self._view.mapFromGlobal(self._carried)
        if not self._view.rect().contains(spot):
            return 0
        if spot.x() < _CARRY_ZONE and self._offset > 0:
            return -1
        past = spot.x() >= self._view.width() - _CARRY_ZONE
        return int(past and self._offset < self.furthest)

    def _carry_on(self) -> None:
        """Scroll a little, and let the marker follow."""
        direction = self._carry_direction()
        if not direction or not self._bar.awaits_drop:
            self._carry.stop()
            return
        self.scroll_to(self._offset + direction * _CARRY_STEP)
        self._bar.carry_over(self._carried)
