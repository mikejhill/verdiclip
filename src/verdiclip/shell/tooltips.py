"""Show tooltips soon, and wrap long ones instead of letting them span the screen."""

from __future__ import annotations

import html
from typing import Final, override

from PySide6 import QtGui
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QHelpEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QMenu, QToolTip, QWidget

from verdiclip.app_filters import AppFilter

WRAP_AFTER: Final = 70
"""Plain tooltips longer than this many characters are wrapped."""

SHOW_AFTER_MS: Final = 300
"""How long the pointer rests before a tooltip shows; Qt's own wait is 700 ms."""
NEXT_AFTER_MS: Final = 20
"""The same while another tooltip is showing, as Qt has it."""
DISMISSING: Final = frozenset(
    {
        QEvent.Type.KeyPress,
        QEvent.Type.Leave,
        QEvent.Type.MouseButtonPress,
        QEvent.Type.ShortcutOverride,  # A shortcut's key never arrives as a press
        QEvent.Type.Wheel,
    }
)


def wrapped(text: str) -> str:
    """Return ``text`` as rich text if it is long and plain, else unchanged.

    Qt shows plain-text tooltips on one line however long they are, but
    word-wraps rich text to a readable width.
    """
    if len(text) <= WRAP_AFTER or QtGui.Qt.mightBeRichText(text):
        return text
    return "<qt>" + html.escape(text, quote=False).replace("\n", "<br>") + "</qt>"


class TooltipWrapper(AppFilter):
    """Application event filter that shows tooltips soon, long plain ones wrapped.

    Widgets keep their plain ``toolTip()`` text (for accessibility and tests);
    only the popup is rewritten when it is about to show.

    The wait is timed here because Qt takes it from the application's style, and
    a style written in Python would slow down everything that is drawn. Qt's own,
    later request then finds the tooltip already showing.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._at = QPoint()
        self._rest = QTimer(self)
        self._rest.setSingleShot(True)
        self._rest.timeout.connect(self._ask)

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Show a wrapped popup for a long plain tooltip, else let Qt handle it."""
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            self._pointer_moved(event)
            return False
        if kind in DISMISSING:
            self._rest.stop()
            return False
        if kind != QEvent.Type.ToolTip or not isinstance(watched, QWidget):
            return False
        if not isinstance(event, QHelpEvent):
            return False
        text, area = self._tooltip(watched, event)
        shown = wrapped(text)
        if shown == text:
            return False
        QToolTip.showText(event.globalPos(), shown, watched, area)
        return True

    def _pointer_moved(self, event: QEvent) -> None:
        """Wait for the pointer to rest, unless it is dragging."""
        if not isinstance(event, QMouseEvent):
            return
        if event.buttons() != Qt.MouseButton.NoButton:
            self._rest.stop()
            return
        self._at = event.globalPosition().toPoint()
        self._rest.start(NEXT_AFTER_MS if QToolTip.isVisible() else SHOW_AFTER_MS)

    def _ask(self) -> None:
        """Ask the control under the pointer for its tooltip, as Qt does later."""
        # widgetAt() returns None off any window, which its stub hides
        under: QWidget | None = QApplication.widgetAt(self._at)
        if under is None or not self._in_use(under):
            return
        at = under.mapFromGlobal(self._at)
        QApplication.sendEvent(under, QHelpEvent(QEvent.Type.ToolTip, at, self._at))

    @staticmethod
    def _in_use(widget: QWidget) -> bool:
        """Return whether Qt would show tooltips in the window of ``widget``."""
        window: QWidget | None = widget.window()
        while window is not None:
            always = Qt.WidgetAttribute.WA_AlwaysShowToolTips
            if window.isActiveWindow() or window.testAttribute(always):
                return True
            parent = window.parentWidget()
            window = parent.window() if parent is not None else None
        return False

    @staticmethod
    def _tooltip(widget: QWidget, event: QHelpEvent) -> tuple[str, QRect]:
        """Return the tooltip Qt would show for ``event``, and where it applies."""
        if isinstance(widget, QMenu):
            # actionAt() returns None off any action, which its stub hides
            action = next(
                (
                    a
                    for a in widget.actions()
                    if widget.actionGeometry(a).contains(event.pos())
                ),
                None,
            )
            # A menu action's tooltip defaults to its text; Qt hides that one
            if (
                not widget.toolTipsVisible()
                or action is None
                or action.toolTip() == action.text().replace("&", "")
            ):
                return "", QRect()
            return action.toolTip(), widget.actionGeometry(action)
        return widget.toolTip(), QRect()
