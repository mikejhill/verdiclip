"""Closing several tabs at once, from the keyboard, the menu, and a tab's menu."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QPlainTextEdit
from pytestqt.qtbot import QtBot

from verdiclip.document.document import Document
from verdiclip.editor.close_prompt import CloseChoice, ClosePrompt
from verdiclip.editor.session import EditorSession
from verdiclip.editor.window import EditorOptions, EditorWindow
from verdiclip.editor.workspace import Workspace
from verdiclip.geometry import Point
from verdiclip.output.delivery import ImageDelivery
from verdiclip.settings import EditorSettings, OutputSettings

pytestmark = pytest.mark.ux

CTRL = Qt.KeyboardModifier.ControlModifier
CLOSE_ALL = CTRL | Qt.KeyboardModifier.ShiftModifier
CLOSE_OTHERS = CTRL | Qt.KeyboardModifier.AltModifier

type OpenTabs = Callable[..., EditorWindow]


@pytest.fixture
def owner(qtbot: QtBot) -> Iterator[Workspace]:
    """Own only this test's windows, and close them without asking."""
    workspace = Workspace()
    yield workspace
    for window in workspace.windows:
        window.set_confirm_close(confirm=False)
    workspace.close_all()
    workspace.parking.deleteLater()
    qtbot.wait(0)


@pytest.fixture
def open_tabs(
    owner: Workspace, sample_image: QImage, tmp_path: Path, qtbot: QtBot
) -> OpenTabs:
    """Return a function that opens a focused window with the named tabs."""
    delivery = ImageDelivery(OutputSettings(directory=tmp_path))

    def open_them(*titles: str, unsaved: tuple[str, ...] = ()) -> EditorWindow:
        def open_one(title: str, *, new_window: bool) -> EditorWindow:
            session = EditorSession(
                Document(sample_image),
                EditorSettings(),
                delivered=title not in unsaved,
            )
            options = EditorOptions(title=title)
            return owner.open_document(
                session, delivery, options, new_window=new_window
            )

        window = open_one(titles[0], new_window=True)
        window.activateWindow()
        qtbot.waitUntil(lambda: QApplication.activeWindow() is window)
        for title in titles[1:]:
            assert open_one(title, new_window=False) is window
        window.canvas.setFocus()
        return window

    return open_them


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> list[CloseChoice]:
    """Answer each unsaved-changes prompt in turn; one too many fails."""
    queue: list[CloseChoice] = []
    monkeypatch.setattr(ClosePrompt, "ask", lambda _prompt, _parent: queue.pop(0))
    return queue


def names(window: EditorWindow) -> list[str]:
    """Return the tabs' names in order."""
    return [window.tab_bar.tabText(i) for i in range(window.tab_bar.count())]


def tab_menu(window: EditorWindow, index: int) -> QMenu:
    """Open a tab's own menu."""
    window.tab_bar.context_requested.emit(index, window.mapToGlobal(QPoint(10, 10)))
    menu = QApplication.activePopupWidget()
    assert isinstance(menu, QMenu)
    return menu


def choose(menu: QMenu, label: str) -> None:
    """Choose a command by name."""
    next(a for a in menu.actions() if a.text() == label).trigger()
    menu.close()


def test_close_others_keeps_the_current_tab(
    owner: Workspace, open_tabs: OpenTabs
) -> None:
    """UX-TAB-11: Ctrl+Alt+W leaves the current tab, and other windows alone."""
    elsewhere = open_tabs("X", "Y")
    window = open_tabs("A", "B", "C")
    window.activate_page(window.pages[1])

    QTest.keyClick(window.canvas, Qt.Key.Key_W, CLOSE_OTHERS)

    assert names(window) == ["B"]
    assert window.isVisible()
    assert not window.action("close_others").isEnabled()
    assert names(elsewhere) == ["X", "Y"]
    assert len(owner.documents) == 3


def test_close_all_closes_only_this_window(
    owner: Workspace, open_tabs: OpenTabs
) -> None:
    """UX-TAB-11: Ctrl+Shift+W closes the window's tabs, and it with them."""
    elsewhere = open_tabs("X")
    window = open_tabs("A", "B")

    QTest.keyClick(window.canvas, Qt.Key.Key_W, CLOSE_ALL)

    assert owner.windows == (elsewhere,)
    assert not window.isVisible()
    assert len(owner.documents) == 1


def test_close_all_leaves_a_kept_window_empty(
    owner: Workspace, open_tabs: OpenTabs
) -> None:
    """UX-TAB-11, UX-TAB-07: the keep-open setting applies here too."""
    window = open_tabs("A", "B")
    window.set_keep_open_when_empty(keep=True)

    QTest.keyClick(window.canvas, Qt.Key.Key_W, CLOSE_ALL)

    assert owner.windows == (window,)
    assert window.isVisible()
    assert names(window) == []
    assert not window.action("close_all").isEnabled()
    assert not window.action("close_others").isEnabled()
    assert not window.close_all_tabs()
    assert not window.close_other_tabs()


def test_one_cancel_keeps_every_tab(
    open_tabs: OpenTabs, answers: list[CloseChoice]
) -> None:
    """UX-TAB-11: Don't save, then Cancel, closes nothing."""
    window = open_tabs("A", "B", "C", unsaved=("A", "C"))
    window.activate_page(window.pages[1])
    answers += [CloseChoice.DISCARD, CloseChoice.CANCEL]

    QTest.keyClick(window.canvas, Qt.Key.Key_W, CLOSE_ALL)

    assert answers == []
    assert names(window) == ["A •", "B", "C •"]
    assert window.tab_bar.currentIndex() == 1
    assert window.eligible


def test_close_others_asks_only_about_what_closes(
    open_tabs: OpenTabs, answers: list[CloseChoice], tmp_path: Path
) -> None:
    """UX-TAB-11: the kept tab's unsaved work is not asked about."""
    window = open_tabs("A", "B", "C", unsaved=("A", "B", "C"))
    kept = window.pages[2]
    answers += [CloseChoice.SAVE, CloseChoice.DISCARD]

    QTest.keyClick(window.canvas, Qt.Key.Key_W, CLOSE_OTHERS)

    assert answers == []
    assert window.pages == (kept,)
    assert not kept.record.session.history.is_delivered
    assert len(list(tmp_path.glob("*.png"))) == 1


def test_tab_menu_keeps_the_tab_it_was_opened_on(open_tabs: OpenTabs) -> None:
    """UX-TAB-11: a background tab's menu keeps that tab, not the current one."""
    window = open_tabs("A", "B", "C")
    assert window.tab_bar.currentIndex() == 2

    choose(tab_menu(window, 0), "Close other tabs")
    assert names(window) == ["A"]

    menu = tab_menu(window, 0)
    others = next(a for a in menu.actions() if a.text() == "Close other tabs")
    assert not others.isEnabled()
    choose(menu, "Close all tabs")
    assert not window.isVisible()


def test_keys_work_while_typing(open_tabs: OpenTabs) -> None:
    """UX-TAB-11: text being typed is kept on the tab that stays."""
    window = open_tabs("A", "B")
    page = window.pages[1]
    page.edit_text(None, Point(5, 5))
    widget = page.canvas.editors.widget
    assert isinstance(widget, QPlainTextEdit)
    QTest.keyClicks(widget, "note")

    QTest.keyClick(widget, Qt.Key.Key_W, CLOSE_OTHERS)

    assert window.pages == (page,)
    page.suspend()
    assert len(page.record.session.document.annotations) == 1


def test_menu_lists_the_close_commands_together(open_tabs: OpenTabs) -> None:
    """UX-TAB-11, UX-G-17: the three end the menu, with their shortcuts."""
    window = open_tabs("A", "B")
    menu = window.menuBar().actions()[0].menu()
    assert isinstance(menu, QMenu)
    shown = [
        (a.text().replace("&", ""), a.shortcut().toString())
        for a in menu.actions()[-3:]
    ]
    assert shown == [
        ("Close", "Ctrl+W"),
        ("Close other tabs", "Ctrl+Alt+W"),
        ("Close all tabs", "Ctrl+Shift+W"),
    ]
