"""Long tooltips wrap instead of spanning the screen."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QPoint
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QMenu, QToolTip

from verdiclip.shell.settings_dialog import METADATA_TITLE_TIP
from verdiclip.shell.tooltips import TooltipWrapper, wrapped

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
    qapp.removeEventFilter(installed)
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
