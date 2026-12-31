"""Round the corners of menus, drop-down lists, and tooltips."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final, override

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QWidget

from verdiclip.app_filters import AppFilter
from verdiclip.platform.window_corners import round_corners

_POPUPS: Final = (Qt.WindowType.Popup, Qt.WindowType.ToolTip)


class PopupCorners(AppFilter):
    """Application event filter that rounds each popup as it is shown."""

    def __init__(
        self,
        parent: QObject | None = None,
        rounder: Callable[[int], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self._round = rounder or round_corners

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Round a popup, and always let Qt handle the event."""
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QWidget)
            and watched.isWindow()
            and watched.windowType() in _POPUPS
        ):
            self._round(int(watched.winId()))
        return False
