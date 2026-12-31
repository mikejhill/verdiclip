"""The Settings sidebar behaves as a tab bar laid out in rows."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel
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


def test_current_pointed_and_focused_rows_look_different(tabs: SidebarTabs) -> None:
    """The current row is tinted, and focus and hover both show."""
    bar = tabs.tabBar()
    bar.clearFocus()
    corner = QPoint(12, 6)  # Inside a row's fill, clear of its icon

    def color(index: int) -> QColor:
        return bar.grab().toImage().pixelColor(bar.tabRect(index).topLeft() + corner)

    window = bar.palette().color(QPalette.ColorRole.Window)
    assert color(0) != window
    assert color(1) == window
    plain = bar.grab().toImage()
    bar.setFocus()
    assert bar.grab().toImage() != plain
    # Qt drops a move to where an earlier test left the pointer
    QTest.mouseMove(bar, bar.tabRect(1).center() + QPoint(1, 1))
    QTest.mouseMove(bar, bar.tabRect(1).center())
    assert color(1) != window
