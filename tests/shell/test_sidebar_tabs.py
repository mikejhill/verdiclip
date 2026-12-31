"""The Settings sidebar behaves as a tab bar laid out in rows."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QHoverEvent, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QTabBar
from pytestqt.qtbot import QtBot

from verdiclip.design import LIGHT, build_palette
from verdiclip.shell.sidebar_tabs import SidebarTabs


@pytest.fixture
def tabs(qtbot: QtBot) -> SidebarTabs:
    """Three shown pages."""
    widget = SidebarTabs()
    qtbot.addWidget(widget)
    widget.setPalette(build_palette(LIGHT))
    for title, glyph in (
        ("General", "general"),
        ("Keys", "hotkeys"),
        ("Out", "output"),
    ):
        widget.add_page(QLabel(title), title, glyph)
    widget.resize(600, 300)
    widget.show()
    qtbot.waitExposed(widget)
    return widget


def row_color(bar: QTabBar, index: int) -> QColor:
    """Return the color inside row ``index``'s fill, clear of its icon."""
    image = bar.grab().toImage()
    at = bar.tabRect(index).topLeft() + QPoint(12, 6)
    return image.pixelColor(at * image.devicePixelRatio())


def test_rows_are_stacked_and_clickable(tabs: SidebarTabs) -> None:
    """Rows share a left edge, and a click opens the page."""
    bar = tabs.tabBar()
    first, second = bar.tabRect(0), bar.tabRect(1)
    assert first.left() == second.left()
    assert second.top() >= first.bottom()

    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=second.center())
    assert tabs.currentIndex() == 1


def test_rows_are_only_as_wide_as_the_longest_name(tabs: SidebarTabs) -> None:
    """UX-TRY-04: the sidebar leaves the room to the page."""
    bar = tabs.tabBar()
    before = bar.tabRect(0).width()

    tabs.add_page(QLabel("x"), "A considerably longer name", "output")

    name = bar.fontMetrics().horizontalAdvance("General")
    assert name < before < name + 100
    assert bar.tabRect(0).width() == bar.tabRect(3).width() > before


def test_up_and_down_move_and_stop_at_the_ends(tabs: SidebarTabs) -> None:
    """Arrow keys follow the layout; other keys keep Qt's meaning."""
    bar = tabs.tabBar()
    seen = []
    for key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Down):
        QTest.keyClick(bar, key)
        seen.append(tabs.currentIndex())
    assert seen == [0, 1, 2, 2]
    QTest.keyClick(bar, Qt.Key.Key_Left)
    assert tabs.currentIndex() == 1


def test_current_and_focused_rows_look_different(tabs: SidebarTabs) -> None:
    """The current row is tinted, and focus shows."""
    bar = tabs.tabBar()
    bar.clearFocus()

    def color(index: int) -> QColor:
        return row_color(bar, index)

    window = bar.palette().color(QPalette.ColorRole.Window)
    assert color(0) != window
    assert color(1) == window
    plain = bar.grab().toImage()
    bar.setFocus()
    assert bar.grab().toImage() != plain


def test_row_under_the_pointer_is_tinted(tabs: SidebarTabs) -> None:
    """The tint follows the pointer and goes when it leaves."""
    bar = tabs.tabBar()
    window = bar.palette().color(QPalette.ColorRole.Window)
    away = QPointF(-1, -1)

    def tinted(kind: QEvent.Type, at: QPointF) -> list[bool]:
        # Sent directly: the real pointer can be anywhere on a shared machine
        QApplication.sendEvent(bar, QHoverEvent(kind, at, at, away))
        return [row_color(bar, i) != window for i in (1, 2)]

    second, third = (QPointF(bar.tabRect(i).center()) for i in (1, 2))
    assert tinted(QEvent.Type.HoverEnter, second) == [True, False]
    assert tinted(QEvent.Type.HoverMove, third) == [False, True]
    assert tinted(QEvent.Type.HoverLeave, away) == [False, False]
