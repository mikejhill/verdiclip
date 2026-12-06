"""Wrap long tooltips instead of letting them span the screen."""

from __future__ import annotations

import html
from typing import TYPE_CHECKING, Final, override

from PySide6 import QtGui
from PySide6.QtCore import QEvent, QObject, QRect
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QMenu, QToolTip, QWidget

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

WRAP_AFTER: Final = 70
"""Plain tooltips longer than this many characters are wrapped."""


def wrapped(text: str) -> str:
    """Return ``text`` as rich text if it is long and plain, else unchanged.

    Qt shows plain-text tooltips on one line however long they are, but
    word-wraps rich text to a readable width.
    """
    if len(text) <= WRAP_AFTER or QtGui.Qt.mightBeRichText(text):
        return text
    return "<qt>" + html.escape(text, quote=False).replace("\n", "<br>") + "</qt>"


class TooltipWrapper(QObject):
    """Application event filter that shows long plain tooltips wrapped.

    Widgets keep their plain ``toolTip()`` text (for accessibility and tests);
    only the popup is rewritten when it is about to show.
    """

    @classmethod
    def install(cls, app: QApplication) -> TooltipWrapper:
        """Install a wrapper on ``app`` for its lifetime."""
        wrapper = cls(app)
        app.installEventFilter(wrapper)
        return wrapper

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Show a wrapped popup for a long plain tooltip, else let Qt handle it."""
        if event.type() != QEvent.Type.ToolTip or not isinstance(watched, QWidget):
            return False
        if not isinstance(event, QHelpEvent):
            return False
        text, area = self._tooltip(watched, event)
        shown = wrapped(text)
        if shown == text:
            return False
        QToolTip.showText(event.globalPos(), shown, watched, area)
        return True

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
