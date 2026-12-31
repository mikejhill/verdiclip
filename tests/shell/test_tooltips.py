"""Tooltips show soon, and long ones wrap instead of spanning the screen."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QHelpEvent, QKeyEvent, QKeySequence, QMouseEvent, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QMenu, QToolTip, QWidget

from verdiclip.shell.settings_dialog import METADATA_TITLE_TIP
from verdiclip.shell.tooltips import SHOW_AFTER_MS, TooltipWrapper, wrapped

if TYPE_CHECKING:
    from collections.abc import Iterator

    from pytestqt.qtbot import QtBot

import pytest

SHORT = "Line width in pixels"


@pytest.fixture
def wrapper(qapp: QApplication) -> Iterator[TooltipWrapper]:
    """Install the wrapper on the test app, then remove it."""
    installed = TooltipWrapper.install(qapp)
    yield installed
    installed.remove()
    QToolTip.hideText()


def tip_label() -> QLabel | None:
    """Return the visible tooltip popup, if any."""
    return next(
        (
            w
            for w in QApplication.topLevelWidgets()
            if w.inherits("QTipLabel") and w.isVisible() and isinstance(w, QLabel)
        ),
        None,
    )


class TestWrapped:
    """Which texts become rich text."""

    def test_short_text_is_left_alone(self) -> None:
        """Short tips already fit."""
        assert wrapped(SHORT) == SHORT

    def test_long_plain_text_becomes_escaped_rich_text(self) -> None:
        """Markup characters stay literal and line breaks survive."""
        # Qt 6.11 reads "< b ... >" as a tag, so keep the brackets apart
        text = "a > b & c < d\n" + "x" * 80

        assert wrapped(text) == ("<qt>a &gt; b &amp; c &lt; d<br>" + "x" * 80 + "</qt>")

    def test_rich_text_is_left_alone(self) -> None:
        """Qt already wraps rich text."""
        text = "<b>Bold</b> " + "x" * 80

        assert wrapped(text) == text


class TestTooltipWrapper:
    """The popup is wrapped; the widget keeps its plain tooltip."""

    def test_long_tooltip_shows_wrapped(
        self, qtbot: QtBot, wrapper: TooltipWrapper
    ) -> None:
        """The settings window-title tip shows at a readable width."""
        del wrapper
        box = QCheckBox("Window title")
        box.setToolTip(METADATA_TITLE_TIP)
        qtbot.addWidget(box)
        box.show()
        event = QHelpEvent(
            QEvent.Type.ToolTip, QPoint(2, 2), box.mapToGlobal(QPoint(2, 2))
        )

        QApplication.sendEvent(box, event)

        label = tip_label()
        assert label is not None
        assert label.wordWrap()
        assert label.text() == wrapped(METADATA_TITLE_TIP)
        assert (
            label.width()
            < label.fontMetrics().horizontalAdvance(METADATA_TITLE_TIP) / 2
        )
        assert box.toolTip() == METADATA_TITLE_TIP

    def test_short_tooltip_is_left_to_qt(
        self, qtbot: QtBot, wrapper: TooltipWrapper
    ) -> None:
        """Short tips pass through untouched."""
        box = QCheckBox("Width")
        box.setToolTip(SHORT)
        qtbot.addWidget(box)
        event = QHelpEvent(QEvent.Type.ToolTip, QPoint(2, 2), QPoint(2, 2))

        assert not wrapper.eventFilter(box, event)

    def test_menu_action_tooltip_shows_wrapped(
        self, qtbot: QtBot, wrapper: TooltipWrapper
    ) -> None:
        """Tray menu entries with long tips wrap too."""
        menu = QMenu()
        qtbot.addWidget(menu)
        menu.setToolTipsVisible(True)
        action = menu.addAction("Universal capture")
        action.setToolTip(METADATA_TITLE_TIP)
        menu.show()
        pos = menu.actionGeometry(action).center()
        event = QHelpEvent(QEvent.Type.ToolTip, pos, menu.mapToGlobal(pos))

        assert wrapper.eventFilter(menu, event)
        label = tip_label()
        assert label is not None
        assert label.text() == wrapped(METADATA_TITLE_TIP)

    @pytest.mark.parametrize("visible", [True, False], ids=["default-tip", "tips-off"])
    def test_menu_without_a_real_tip_is_left_to_qt(
        self, qtbot: QtBot, wrapper: TooltipWrapper, *, visible: bool
    ) -> None:
        """Default (text) tips and menus with tips off show nothing new."""
        menu = QMenu()
        qtbot.addWidget(menu)
        menu.setToolTipsVisible(visible)
        action = menu.addAction("x" * 90)
        if not visible:
            action.setToolTip(METADATA_TITLE_TIP)
        pos = menu.actionGeometry(action).center()
        event = QHelpEvent(QEvent.Type.ToolTip, pos, pos)

        assert not wrapper.eventFilter(menu, event)

    def test_other_events_are_ignored(
        self, qtbot: QtBot, wrapper: TooltipWrapper
    ) -> None:
        """Only tooltip requests are filtered."""
        box = QCheckBox()
        box.setToolTip(METADATA_TITLE_TIP)
        qtbot.addWidget(box)

        assert not wrapper.eventFilter(box, QEvent(QEvent.Type.Enter))

    def test_menu_gap_is_left_to_qt(
        self, qtbot: QtBot, wrapper: TooltipWrapper
    ) -> None:
        """Between or below actions there is no tip to wrap."""
        menu = QMenu()
        qtbot.addWidget(menu)
        menu.setToolTipsVisible(True)
        menu.addAction("Capture").setToolTip(METADATA_TITLE_TIP)
        outside = QPoint(-5, -5)

        assert not wrapper.eventFilter(
            menu, QHelpEvent(QEvent.Type.ToolTip, outside, outside)
        )


def move_over(
    widget: QWidget, buttons: Qt.MouseButton = Qt.MouseButton.NoButton
) -> None:
    """Move the pointer to the middle of ``widget``."""
    at = QPointF(widget.rect().center())
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        at,
        QPointF(widget.mapToGlobal(widget.rect().center())),
        Qt.MouseButton.NoButton,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(widget, event)


class TestWait:
    """UX-G-14: how long the pointer rests before a tooltip shows."""

    @pytest.fixture
    def box(self, qtbot: QtBot, wrapper: TooltipWrapper) -> QCheckBox:
        """A control with a tooltip in the active window."""
        del wrapper
        box = QCheckBox("Width")
        box.setToolTip(SHORT)
        qtbot.addWidget(box)
        box.show()
        box.activateWindow()
        qtbot.waitUntil(box.isActiveWindow)
        return box

    def test_shows_sooner_than_qt_does(self, qtbot: QtBot, box: QCheckBox) -> None:
        """A resting pointer gets the tooltip after the short wait, not before."""
        move_over(box)
        assert tip_label() is None

        qtbot.waitUntil(lambda: tip_label() is not None, timeout=SHOW_AFTER_MS + 250)

        label = tip_label()
        assert label is not None
        assert label.text() == SHORT

    def test_a_key_or_drag_cancels_it(self, qtbot: QtBot, box: QCheckBox) -> None:
        """Someone at work isn't waiting for an explanation."""
        move_over(box)
        none = Qt.KeyboardModifier.NoModifier
        QApplication.sendEvent(
            box, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F13, none)
        )
        qtbot.wait(SHOW_AFTER_MS + 100)
        assert tip_label() is None

        move_over(box)
        move_over(box, Qt.MouseButton.LeftButton)
        qtbot.wait(SHOW_AFTER_MS + 100)
        assert tip_label() is None

    def test_a_shortcut_cancels_it(self, qtbot: QtBot, box: QCheckBox) -> None:
        """Qt takes a shortcut's key before any control sees it pressed."""
        used: list[bool] = []
        QShortcut(QKeySequence("R"), box, lambda: used.append(True))
        move_over(box)
        QTest.keyClick(box, Qt.Key.Key_R)
        assert used

        qtbot.wait(SHOW_AFTER_MS + 100)
        assert tip_label() is None

    def test_an_inactive_window_shows_none(self, qtbot: QtBot, box: QCheckBox) -> None:
        """As in Qt, only the window in use explains itself."""
        other = QWidget()
        qtbot.addWidget(other)
        other.setGeometry(600, 600, 50, 50)
        other.show()
        other.activateWindow()
        qtbot.waitUntil(other.isActiveWindow)

        move_over(box)
        qtbot.wait(SHOW_AFTER_MS + 100)

        assert tip_label() is None

    def test_nothing_under_the_pointer(self, qtbot: QtBot, box: QCheckBox) -> None:
        """A control that closed meanwhile is no longer asked."""
        move_over(box)
        box.hide()
        qtbot.wait(SHOW_AFTER_MS + 100)

        assert tip_label() is None
