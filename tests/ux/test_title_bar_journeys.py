"""The editor's own title bar: tabs, window buttons, and room to drag."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QWidget
from pytestqt.qtbot import QtBot
from tests.ux.conftest import User

from verdiclip.editor.close_prompt import CloseChoice, ClosePrompt
from verdiclip.editor.tab_strip import TabStrip
from verdiclip.editor.title_bar import TitleBar, WindowButton
from verdiclip.editor.window import EditorWindow
from verdiclip.platform.title_frame import FrameArea
from verdiclip.settings import Theme
from verdiclip.shell.theme import ThemeManager

pytestmark = pytest.mark.ux


class Bar:
    """A window's title bar, as its user and Windows see it."""

    def __init__(self, window: EditorWindow) -> None:
        self.window = window
        bar = window.findChild(TitleBar)
        assert bar is not None
        self.widget = bar

    def button(self, name: str) -> WindowButton:
        """Return the window button called ``name``."""
        return next(b for b in self.widget.buttons if b.accessibleName() == name)

    def click(self, name: str) -> None:
        """Click a window button."""
        QTest.mouseClick(self.button(name), Qt.MouseButton.LeftButton)
        QApplication.processEvents()

    def place(self, widget: QWidget) -> QRect:
        """Return where ``widget`` is in the window."""
        return QRect(widget.mapTo(self.window, QPoint(0, 0)), widget.size())

    def area(self, x: int, y: int) -> FrameArea:
        """Return what Windows is told is at a spot in the window."""
        scale = self.window.devicePixelRatioF()
        return self.window.frame_area(x * scale, y * scale)


def draw_a_box(user: User) -> None:
    """Make a change that isn't saved or copied."""
    user.key(Qt.Key.Key_R)
    user.drag((40, 40), (120, 100))
    user.key(Qt.Key.Key_Escape)


@pytest.fixture
def bar(user: User) -> Bar:
    """The title bar of an editor with one image."""
    return Bar(user.window)


def test_taskbar_title_is_short_and_plain(user: User) -> None:
    """UX-G-16: the name, whether it is saved, and the app, with a hyphen."""
    assert user.window.windowTitle() == "Screenshot - VerdiClip"
    draw_a_box(user)
    assert user.window.windowTitle() == "• Screenshot - VerdiClip"
    user.shortcut("Ctrl+S")
    saved = user.window.saved_path
    assert saved is not None
    assert user.window.windowTitle() == f"{saved.name} - VerdiClip"


def test_tabs_are_in_the_title_bar(bar: Bar) -> None:
    """UX-G-16: the top of the window is the menu button, tabs, window buttons."""
    tabs, menu = bar.place(bar.window.tab_bar), bar.place(bar.window.menuBar())
    close = bar.place(bar.button("Close"))
    assert tabs.top() == close.top() == 0
    assert close.right() == bar.window.width() - 1
    assert tabs.right() < bar.place(bar.button("Minimize")).left()
    assert menu.left() == 0
    assert menu.right() < tabs.left() < 60
    assert abs(menu.center().y() - tabs.center().y()) <= 1


def open_popup(qtbot: QtBot) -> QMenu:
    """Return the menu on top once one is open."""
    qtbot.waitUntil(lambda: isinstance(QApplication.activePopupWidget(), QMenu))
    menu = QApplication.activePopupWidget()
    assert isinstance(menu, QMenu)
    return menu


def names(menu: QMenu) -> list[str]:
    """Return the names in ``menu``, without lines."""
    return [a.text().replace("&", "") for a in menu.actions() if a.text()]


def test_menu_button_opens_every_command(qtbot: QtBot, bar: Bar) -> None:
    """UX-G-17: file commands at once, the rest one level down."""
    button = bar.window.menuBar()
    QTest.mouseClick(
        button,
        Qt.MouseButton.LeftButton,
        pos=button.actionGeometry(button.actions()[0]).center(),
    )
    menu = open_popup(qtbot)
    assert names(menu) == [
        "New window",
        "Open image or video…",
        "Save",
        "Save as…",
        "Copy image",
        "Print…",
        "Edit",
        "Image",
        "View",
        "Window",
        "Tools",
        "Settings…",
        "Help",
        "Close",
        "Close other tabs",
        "Close all tabs",
    ]
    letters = [
        a.text()[a.text().index("&") + 1].lower() for a in menu.actions() if a.text()
    ]
    assert len(set(letters)) == len(letters), "Each letter must choose one thing"
    menu.close()


@pytest.mark.parametrize(
    ("keys", "first"),
    [
        ("Alt+F", "New window"),
        ("Alt+E", "Undo"),
        ("Alt+I", "Rotate left"),
        ("Alt+V", "Zoom in"),
        ("Alt+W", "Next tab"),
        ("Alt+T", "Select"),
        ("Alt+H", "Documentation"),
    ],
)
def test_familiar_keys_open_their_menus(
    qtbot: QtBot, user: User, keys: str, first: str
) -> None:
    """UX-G-17: Alt and a letter still work without a menu bar."""
    user.shortcut(keys)
    menu = open_popup(qtbot)
    assert names(menu)[0] == first
    corner = user.window.menuBar().mapToGlobal(QPoint(0, 0))
    assert menu.x() <= corner.x() + 10
    assert menu.y() > corner.y()
    while (popup := QApplication.activePopupWidget()) is not None:
        popup.close()


def test_alt_alone_reaches_the_menu(qtbot: QtBot, user: User) -> None:
    """UX-G-17: as in any Windows app, then Down opens it."""
    QTest.keyClick(user.window, Qt.Key.Key_Alt)
    bar = user.window.menuBar()
    assert bar.activeAction() is bar.actions()[0]
    QTest.keyClick(bar, Qt.Key.Key_Down)
    menu = open_popup(qtbot)
    assert names(menu)[0] == "New window"
    menu.close()


def test_window_buttons_do_what_they_say(bar: Bar) -> None:
    """UX-G-16: maximize turns into restore and back."""
    bar.click("Maximize")
    assert bar.window.isMaximized()
    bar.click("Restore")
    assert not bar.window.isMaximized()
    assert bar.button("Maximize").toolTip() == "Maximize"
    bar.click("Minimize")
    assert bar.window.isMinimized()


def test_close_button_asks_like_any_other_close(
    user: User, bar: Bar, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UX-G-06 holds for the close button the window draws itself."""
    draw_a_box(user)
    asked: list[EditorWindow] = []

    def cancel(_prompt: ClosePrompt, parent: EditorWindow) -> CloseChoice:
        asked.append(parent)
        return CloseChoice.CANCEL

    monkeypatch.setattr(ClosePrompt, "ask", cancel)
    bar.click("Close")
    assert asked == [bar.window]
    assert bar.window.isVisible()


def test_windows_is_told_what_each_part_is(bar: Bar) -> None:
    """UX-G-16: empty parts move the window, and tabs stay tabs."""
    tab = bar.window.tab_bar.tabRect(0)
    tabs = bar.place(bar.window.tab_bar)
    middle = tabs.center().y()
    on_tab = tabs.left() + tab.center().x()
    assert bar.area(on_tab, middle) is FrameArea.CONTENT
    assert bar.area(tabs.left() + tab.right() + 20, middle) is FrameArea.DRAG
    assert bar.area(tabs.right() + 10, middle) is FrameArea.DRAG
    assert bar.area(tabs.left() // 2, middle) is FrameArea.CONTENT
    maximize = bar.place(bar.button("Maximize"))
    assert bar.area(maximize.center().x(), 1) is FrameArea.MAXIMIZE
    for name in ("Minimize", "Close"):
        spot = bar.place(bar.button(name)).center()
        assert bar.area(spot.x(), 1) is FrameArea.CONTENT
    assert bar.area(on_tab, tabs.bottom() + 20) is FrameArea.CONTENT


def test_close_cross_of_a_tab_is_not_a_handle(bar: Bar) -> None:
    """A press on it closes the tab, rather than moving the window."""
    strip = bar.window.tab_bar
    QApplication.processEvents()
    cross = strip.tabButton(0, strip.ButtonPosition.RightSide)
    spot = bar.place(cross).center()
    assert bar.area(spot.x(), spot.y()) is FrameArea.CONTENT


def test_top_edge_resizes_until_maximized(bar: Bar) -> None:
    """UX-G-16: maximized, the topmost pixels belong to the tabs."""
    tabs = bar.place(bar.window.tab_bar)
    on_tab = tabs.left() + bar.window.tab_bar.tabRect(0).center().x()
    assert bar.area(on_tab, 3) is FrameArea.TOP
    assert bar.area(on_tab, 4) is FrameArea.CONTENT
    assert bar.area(tabs.right() + 10, 5) is FrameArea.TOP
    assert bar.area(tabs.right() + 10, 6) is FrameArea.DRAG
    bar.click("Maximize")
    assert bar.area(on_tab, 0) is FrameArea.CONTENT
    assert bar.area(bar.place(bar.window.tab_bar).right() + 10, 0) is FrameArea.DRAG


def test_many_tabs_leave_room_to_drag(
    qtbot: QtBot, bar: Bar, open_editor: Callable[[QImage], User]
) -> None:
    """UX-G-16: a full strip scrolls, and the window can still be moved."""
    del open_editor
    bar.window.resize(bar.window.minimumSize())
    strip = bar.window.tab_bar
    for number in range(12):
        strip.addTab(f"2027-01-01_10-00-{number:02}_Screenshot.png")
    qtbot.wait(20)
    assert bar.window.width() == bar.window.minimumWidth()
    view = bar.window.findChild(TabStrip)
    assert isinstance(view, TabStrip)
    assert view.list_button.isVisible()
    spot = bar.place(view.list_button).center()
    assert bar.area(spot.x(), spot.y()) is FrameArea.CONTENT
    tabs, minimize = bar.place(view), bar.place(bar.button("Minimize"))
    assert minimize.left() - tabs.right() > 40
    assert bar.area(tabs.right() + 10, tabs.center().y()) is FrameArea.DRAG


def test_window_without_tabs_shows_its_name(bar: Bar) -> None:
    """UX-TAB-07: there is nothing else to say what the window is."""
    bar.window.set_keep_open_when_empty(keep=True)
    bar.window.session.history.mark_delivered()
    assert bar.widget.title == ""
    bar.window.close_tab()
    assert bar.widget.title == bar.window.windowTitle() == "VerdiClip"
    assert not bar.window.tab_bar.isVisible()
    assert bar.area(200, 18) is FrameArea.DRAG


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_buttons_light_up_under_the_pointer(bar: Bar, theme: Theme) -> None:
    """UX-G-16: close turns red, and the others get a wash."""

    def corner(button: WindowButton) -> QColor:
        return button.grab().toImage().pixelColor(2, 2)

    ThemeManager.apply(theme)
    try:
        close, maximize = bar.button("Close"), bar.button("Maximize")
        rest = corner(maximize)
        assert corner(close) == rest
        bar.window.show_maximize_state(hovered=True, pressed=False)
        hovered = corner(maximize)
        bar.window.show_maximize_state(hovered=True, pressed=True)
        assert len({rest.name(), hovered.name(), corner(maximize).name()}) == 3
        bar.window.show_maximize_state(hovered=False, pressed=False)
        assert corner(maximize) == rest
        close.set_native_state(hovered=True, pressed=False)
        assert corner(close).name() == "#c42b1c"
    finally:
        ThemeManager.apply(Theme.SYSTEM)


def test_title_bar_fades_while_another_window_is_active(qtbot: QtBot, bar: Bar) -> None:
    """UX-G-16: as Windows fades its own."""

    def darkest(button: WindowButton) -> int:
        image = button.grab().toImage()
        rest = image.pixelColor(0, 0).lightness()
        spots = ((x, y) for x in range(image.width()) for y in range(image.height()))
        return max(abs(image.pixelColor(x, y).lightness() - rest) for x, y in spots)

    minimize = bar.button("Minimize")
    active = darkest(minimize)
    other = QWidget()
    qtbot.addWidget(other)
    other.show()
    other.activateWindow()
    qtbot.waitUntil(lambda: not bar.window.isActiveWindow())
    assert darkest(minimize) < active
