"""Tabs that don't fit get narrower, then scroll (UX-TAB-10)."""

from __future__ import annotations

from itertools import pairwise

import pytest
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QToolButton
from pytestqt.qtbot import QtBot

from verdiclip.editor.tab_bar import DocumentTabBar, ShortName
from verdiclip.editor.tab_strip import TabStrip


def capture(number: int) -> str:
    """Return the name of a saved capture."""
    return f"2027-01-01_10-{number:02d}-30_Screenshot.png"


class Strip:
    """A shown strip of captures."""

    def __init__(self, qtbot: QtBot, count: int, width: int = 800) -> None:
        self.bar = DocumentTabBar(36)
        self.strip = TabStrip(self.bar)
        qtbot.addWidget(self.strip)
        self.strip.resize(width, 36)
        self.strip.show()
        for number in range(count):
            self.bar.addTab(capture(number))

    @property
    def widths(self) -> list[int]:
        """The width of each tab."""
        return [self.bar.tabRect(i).width() for i in range(self.bar.count())]

    def shows(self, index: int) -> bool:
        """Return whether all of a tab is in view."""
        tab = self.bar.tabRect(index).translated(self.bar.pos())
        view = self.bar.parentWidget()
        assert view is not None
        return view.rect().contains(tab)

    def turn_wheel(self, pixels: QPoint, angle: QPoint) -> None:
        """Turn the wheel over the tabs."""
        window = self.strip.windowHandle()
        assert window is not None
        QTest.wheelEvent(window, QPointF(100, 18), angle, pixels)


@pytest.mark.parametrize(
    ("name", "stem", "mark"),
    [
        ("2027-01-01_10-05-30_Trail map.png", "10-05-30_Trail map", ""),
        ("2027-01-01_10-05-30_Trail map.PNG •", "10-05-30_Trail map", " •"),
        ("Trail map.jpeg •", "Trail map", " •"),
        ("notes v1.2", "notes v1.2", ""),
        ("2027-01-01.png", "2027-01-01", ""),
        (".png", ".png", ""),
    ],
)
def test_short_name_leaves_out_what_captures_share(
    name: str, stem: str, mark: str
) -> None:
    """UX-TAB-09: the time of a capture comes first, and the mark stays."""
    short = ShortName.of(name)
    assert (short.stem, short.mark) == (stem, mark)


def test_tabs_that_fit_are_left_alone(qtbot: QtBot) -> None:
    """UX-TAB-10: with room enough, nothing shrinks, scrolls, or is listed."""
    shown = Strip(qtbot, 2)
    assert abs(shown.widths[0] - shown.widths[1]) <= 3  # A 1 is narrower than a 0
    assert shown.widths[0] > 200
    assert shown.strip.furthest == 0
    assert not shown.strip.list_button.isVisible()


def test_tabs_get_narrower_before_they_scroll(qtbot: QtBot) -> None:
    """UX-TAB-10: the widest give way first, and every tab stays in view."""
    shown = Strip(qtbot, 4)
    shown.bar.addTab("a.png")
    assert shown.strip.furthest == 0
    assert all(shown.shows(index) for index in range(5))
    assert shown.widths[4] == 100
    assert 100 < shown.widths[0] < 200


def test_full_strip_still_tells_captures_apart(qtbot: QtBot) -> None:
    """UX-TAB-10: each name keeps the time of its capture."""
    shown = Strip(qtbot, 12)
    names = [shown.bar.shown_name(i, 96) for i in range(12)]
    assert all(name.startswith(f"10-{i:02d}-") for i, name in enumerate(names))
    assert min(shown.widths) >= 140
    assert shown.strip.furthest > 0
    arrows = shown.bar.findChildren(QToolButton)
    assert not any(arrow.isVisible() for arrow in arrows)


def test_wheel_scrolls_and_never_switches_tabs(qtbot: QtBot) -> None:
    """UX-TAB-10: it moves by pixels, either way, and stops at the ends."""
    shown = Strip(qtbot, 12)
    shown.turn_wheel(QPoint(), QPoint(0, -120))
    notch = shown.strip.offset
    assert 0 < notch < shown.widths[0]
    shown.turn_wheel(QPoint(-7, 0), QPoint(-10, 0))
    assert shown.strip.offset == notch + 7
    shown.turn_wheel(QPoint(0, 5000), QPoint())
    assert shown.strip.offset == 0
    shown.turn_wheel(QPoint(0, -50000), QPoint())
    assert shown.strip.offset == shown.strip.furthest
    assert shown.shows(11)
    assert shown.bar.currentIndex() == 0


def test_current_tab_comes_into_view(qtbot: QtBot) -> None:
    """UX-TAB-10: when it changes, and when the strip's room does."""
    shown = Strip(qtbot, 12)
    for index in (11, 4, 0, 7):
        shown.bar.setCurrentIndex(index)
        assert shown.shows(index), index
    shown.strip.resize(300, 36)
    assert shown.shows(7)
    while shown.bar.count() > 1:
        shown.bar.removeTab(0)
    assert shown.strip.offset == shown.strip.furthest == 0
    assert shown.shows(0)


def test_button_lists_every_image_by_its_whole_name(qtbot: QtBot) -> None:
    """UX-TAB-10: choosing one shows it."""
    shown = Strip(qtbot, 12)
    button = shown.strip.list_button
    assert button.isVisible()
    assert button.geometry().right() < shown.strip.width()
    shown.bar.setTabText(3, "Salt & pepper.png")
    menu = button.menu()
    menu.aboutToShow.emit()
    texts = [action.text() for action in menu.actions()]
    assert texts[:3] == [capture(0), capture(1), capture(2)]
    assert texts[3] == "Salt && pepper.png"
    assert [a.isChecked() for a in menu.actions()] == [True] + [False] * 11
    menu.actions()[10].trigger()
    assert shown.bar.currentIndex() == 10
    assert shown.shows(10)


def test_ends_fade_where_more_tabs_are_hidden(qtbot: QtBot) -> None:
    """UX-TAB-10: the fade says which way there is more."""
    shown = Strip(qtbot, 12)
    fades = shown.strip._fades
    ends = []
    for offset in (0, 100, 99999):
        shown.strip.scroll_to(offset)
        ends.append((fades.left, fades.right))
    assert ends == [(False, True), (True, True), (True, False)]
    assert not shown.strip.grab().isNull()


def test_list_brings_back_the_current_tab(qtbot: QtBot) -> None:
    """UX-TAB-10: choosing it again scrolls to it, though nothing else changes."""
    shown = Strip(qtbot, 12)
    shown.strip.scroll_to(99999)
    assert not shown.shows(0)
    menu = shown.strip.list_button.menu()
    menu.aboutToShow.emit()
    menu.actions()[0].trigger()
    assert shown.shows(0)


def test_tab_carried_to_an_end_scrolls_there(qtbot: QtBot) -> None:
    """UX-TAB-10: a tab can be dropped among those out of view."""
    shown = Strip(qtbot, 12)
    view = shown.bar.parentWidget()
    assert view is not None
    followed: list[QPoint] = []
    shown.bar.carried_over.connect(followed.append)
    shown.bar.carry_over(view.mapToGlobal(QPoint(view.width() - 5, 18)))
    qtbot.waitUntil(lambda: shown.strip.offset >= 40)
    assert len(followed) > 2
    shown.bar.show_insertion()  # Dropped, cancelled, or carried elsewhere
    stopped = shown.strip.offset
    qtbot.wait(60)
    assert shown.strip.offset == stopped
    shown.bar.carry_over(view.mapToGlobal(QPoint(5, 18)))
    qtbot.waitUntil(lambda: shown.strip.offset == 0)
    qtbot.waitUntil(lambda: not shown.strip._carry.isActive())


def test_tabs_lie_end_to_end(qtbot: QtBot) -> None:
    """Neither shrinking nor scrolling leaves gaps or overlaps."""
    shown = Strip(qtbot, 9)
    shown.strip.scroll_to(200)
    rects = [shown.bar.tabRect(i) for i in range(9)]
    assert all(a.right() + 1 == b.left() for a, b in pairwise(rects))
    assert shown.bar.tabAt(rects[4].center()) == 4
