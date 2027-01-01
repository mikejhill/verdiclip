"""Pages keep step with tabs that live elsewhere in the window."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from verdiclip.editor.document_tabs import DocumentTabs
from verdiclip.editor.tab_bar import DocumentTabBar


class Strip:
    """Three pages, named for their tabs, the first one current."""

    def __init__(self, qtbot: QtBot) -> None:
        self.bar = DocumentTabBar()
        self.tabs = DocumentTabs(self.bar)
        qtbot.addWidget(self.bar)
        qtbot.addWidget(self.tabs)
        for name in "abc":
            page = QWidget()
            page.setObjectName(name)
            self.tabs.insert_tab(self.tabs.count(), page, name)
        self.changes: list[int] = []
        self.tabs.tab_changed.connect(self.changes.append)

    @property
    def order(self) -> str:
        """The pages' names in order, checked against the tabs'."""
        names = [self._name(i) for i in range(self.tabs.count())]
        assert names == [self.bar.tabText(i) for i in range(self.bar.count())]
        return "".join(names)

    @property
    def shown(self) -> str:
        """The name of the page on show, checked against the current tab."""
        assert self.tabs.currentIndex() == self.bar.currentIndex()
        return self._name(self.tabs.currentIndex())

    def _name(self, index: int) -> str:
        page = self.tabs.widget(index)
        assert page is not None
        return page.objectName()


@pytest.fixture
def strip(qtbot: QtBot) -> Strip:
    """Three tabs."""
    return Strip(qtbot)


@pytest.mark.parametrize("current", [0, 1, 2])
@pytest.mark.parametrize(
    ("origin", "destination", "order"),
    [(0, 2, "bca"), (2, 0, "cab"), (1, 2, "acb"), (1, 0, "bac")],
)
def test_moving_a_tab_moves_its_page(
    strip: Strip, current: int, origin: int, destination: int, order: str
) -> None:
    """The page on show stays on show, wherever its tab goes."""
    strip.bar.setCurrentIndex(current)
    strip.bar.moveTab(origin, destination)
    assert strip.order == order
    assert strip.shown == "abc"[current]


@pytest.mark.parametrize("current", [0, 1, 2])
@pytest.mark.parametrize("removed", [0, 1, 2])
def test_removing_a_tab_lets_go_of_its_page(
    strip: Strip, current: int, removed: int
) -> None:
    """Another page is shown only if the one on show went."""
    strip.bar.setCurrentIndex(current)
    page = strip.tabs.widget(removed)
    strip.tabs.remove_tab(removed)
    assert strip.order == "abc".replace("abc"[removed], "")
    assert page is not None
    assert strip.tabs.indexOf(page) == -1
    if removed != current:
        assert strip.shown == "abc"[current]
    assert strip.shown in strip.order


def test_page_is_on_show_when_its_tab_is_announced(strip: Strip) -> None:
    """Listeners look at the page, not only at the number."""
    seen: list[str] = []
    strip.tabs.tab_changed.connect(lambda _index: seen.append(strip.shown))
    page = strip.tabs.widget(2)
    assert page is not None
    strip.tabs.setCurrentWidget(page)
    assert (strip.changes, seen) == ([2], ["c"])
