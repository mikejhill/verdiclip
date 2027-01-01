"""The editor's title bar in a real Windows frame.

Run on a Windows desktop, as the test platform has no frames:
``$env:QT_QPA_PLATFORM='windows'; uv run pytest tests/editor/test_title_frame_native.py
--no-cov -p no:randomly``
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
from collections.abc import Iterator

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from verdiclip.document.document import Document
from verdiclip.editor.factory import create_editor_window
from verdiclip.editor.session import EditorSession
from verdiclip.editor.title_bar import TitleBar
from verdiclip.editor.window import EditorWindow
from verdiclip.output.delivery import ImageDelivery
from verdiclip.platform import title_frame
from verdiclip.platform.title_frame import FrameArea
from verdiclip.settings import EditorSettings, OutputSettings

pytestmark = pytest.mark.native_desktop

SNAPPABLE = 0x00C00000 | 0x00040000 | 0x00080000 | 0x00010000 | 0x00020000


class NativeWindow:
    """An editor, seen from Windows' side."""

    def __init__(self, window: EditorWindow) -> None:
        self.window = window
        self.handle = int(window.winId())
        self.user32 = ctypes.WinDLL("user32")
        self.user32.SendMessageW.argtypes = (
            ctypes.wintypes.HWND,
            ctypes.wintypes.UINT,
            ctypes.wintypes.WPARAM,
            ctypes.wintypes.LPARAM,
        )
        self.user32.SendMessageW.restype = ctypes.wintypes.LPARAM
        bar = window.findChild(TitleBar)
        assert bar is not None
        self.bar = bar

    @property
    def outer(self) -> ctypes.wintypes.RECT:
        """The whole window on the screen."""
        area = ctypes.wintypes.RECT()
        self.user32.GetWindowRect(ctypes.wintypes.HWND(self.handle), ctypes.byref(area))
        return area

    @property
    def contents(self) -> tuple[int, int, int, int]:
        """The left, top, width, and height of the contents on the screen."""
        area, corner = ctypes.wintypes.RECT(), ctypes.wintypes.POINT(0, 0)
        handle = ctypes.wintypes.HWND(self.handle)
        self.user32.GetClientRect(handle, ctypes.byref(area))
        self.user32.ClientToScreen(handle, ctypes.byref(corner))
        return corner.x, corner.y, area.right, area.bottom

    def hit(self, widget: QWidget, at: QPoint) -> int:
        """Ask Windows what is at a spot in ``widget``."""
        spot = widget.mapTo(self.window, at) * self.window.devicePixelRatioF()
        left, top, _, _ = self.contents
        return self.hit_screen(left + spot.x(), top + spot.y())

    def hit_screen(self, x: int, y: int) -> int:
        """Ask Windows what is at a spot on the screen."""
        where = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
        return int(
            self.user32.SendMessageW(self.handle, title_frame.WM_NCHITTEST, 0, where)
        )

    def click_maximize(self) -> None:
        """Press and release the maximize button as Windows reports it."""
        for kind in (title_frame.WM_NCLBUTTONDOWN, title_frame.WM_NCLBUTTONUP):
            self.user32.SendMessageW(self.handle, kind, int(FrameArea.MAXIMIZE), 0)
        QTest.qWait(400)


@pytest.fixture
def unshown(qtbot: QtBot, sample_image: QImage) -> Iterator[EditorWindow]:
    """An editor, 900 by 600, that has never been shown."""
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        pytest.skip("Requires QT_QPA_PLATFORM=windows")
    session = EditorSession(Document(sample_image), EditorSettings(), delivered=True)
    window = create_editor_window(session, ImageDelivery(OutputSettings()))
    qtbot.addWidget(window)
    window.resize(900, 600)
    yield window
    window.close()


@pytest.fixture
def native(qtbot: QtBot, unshown: EditorWindow) -> NativeWindow:
    """A shown editor, 900 by 600."""
    unshown.show()
    qtbot.waitExposed(unshown)
    QTest.qWait(200)
    return NativeWindow(unshown)


def test_frame_is_an_ordinary_one_without_a_caption(native: NativeWindow) -> None:
    """Snapping, animations, and the shadow depend on the window's styles."""
    style = native.user32.GetWindowLongW(ctypes.wintypes.HWND(native.handle), -16)
    assert style & SNAPPABLE == SNAPPABLE
    _, top, width, height = native.contents
    scale = native.window.devicePixelRatioF()
    assert top == native.outer.top
    assert (width, height) == (round(900 * scale), round(600 * scale))
    assert (native.window.width(), native.window.height()) == (900, 600)


def test_windows_sees_each_part(native: NativeWindow) -> None:
    """Hit codes reach Windows through Qt's event handling."""
    bar, strip = native.bar, native.window.tab_bar
    _, maximize, close = bar.buttons
    middle = bar.height() // 2
    assert native.hit(strip, strip.tabRect(0).center()) == FrameArea.CONTENT
    past = strip.tabRect(0).right() + 30
    assert native.hit(strip, QPoint(past, middle)) == FrameArea.DRAG
    assert native.hit(strip, QPoint(past, 1)) == FrameArea.TOP
    assert native.hit(maximize, maximize.rect().center()) == FrameArea.MAXIMIZE
    assert native.hit(close, close.rect().center()) == FrameArea.CONTENT
    assert native.hit(bar, QPoint(18, middle)) == FrameArea.CONTENT  # The menu
    left, top, _, height = native.contents
    assert native.hit_screen(left - 3, top + height // 2) == 10  # HTLEFT


def test_maximized_window_fits_and_restores(native: NativeWindow) -> None:
    """Nothing is cut off at the top, and the window comes back as it was."""
    before = native.window.geometry()
    native.click_maximize()
    assert native.window.isMaximized()
    area = native.window.screen().availableGeometry()
    shown = native.window.geometry()
    assert shown.top() == area.top()
    assert shown.left() == area.left()
    assert shown.bottom() <= area.bottom()
    native.click_maximize()
    assert not native.window.isMaximized()
    assert native.window.geometry() == before


def test_window_first_shown_maximized_restores_to_its_size(
    unshown: EditorWindow,
) -> None:
    """Its size was asked for before Windows had measured any frame."""
    unshown.showMaximized()
    QTest.qWait(400)
    assert unshown.isMaximized()
    unshown.showNormal()
    QTest.qWait(400)
    assert (unshown.width(), unshown.height()) == (900, 600)


def test_window_placed_before_it_is_shown_stays_there(unshown: EditorWindow) -> None:
    """As a tab dragged out to a new window is."""
    unshown.winId()
    unshown.resize(800, 500)
    unshown.move(120, 140)
    unshown.show()
    QTest.qWait(200)
    shown = NativeWindow(unshown)
    _, top, width, height = shown.contents
    scale = unshown.devicePixelRatioF()
    assert top == shown.outer.top == round(140 * scale)
    assert (width, height) == (round(800 * scale), round(500 * scale))


def test_geometry_survives_hiding_and_moving(native: NativeWindow) -> None:
    """Qt and Windows agree on the frame, so nothing drifts."""
    native.window.move(120, 140)
    QTest.qWait(50)
    before = native.window.geometry()
    for _ in range(3):
        native.window.hide()
        native.window.show()
        QTest.qWait(50)
    native.window.setWindowState(Qt.WindowState.WindowMinimized)
    QTest.qWait(300)
    native.window.setWindowState(Qt.WindowState.WindowNoState)
    QTest.qWait(300)
    assert native.window.geometry() == before
