"""Application-wide event filters that step aside while windows are built."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import ClassVar, Self

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication


class AppFilter(QObject):
    """An event filter on the application, which Qt asks about every event."""

    paused: ClassVar[bool] = False
    active = False  # Installed, even if paused

    @classmethod
    def install(cls, app: QApplication) -> Self:
        """Install this filter on ``app``, once however often it is asked."""
        for child in app.children():
            if isinstance(child, cls) and child.active:
                return child
        installed = cls(app)
        app.installEventFilter(installed)
        installed.active = True
        return installed

    def remove(self) -> None:
        """Stop filtering for good."""
        self.active = False
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.setParent(None)


@contextmanager
def app_filters_paused() -> Generator[None]:
    """Build windows without asking any ``AppFilter`` about it.

    Building one editor window sends thousands of events. Calling Python for
    each made it several times slower to open, and none of them is a popup or a
    tooltip. Don't process events inside: popups shown meanwhile are missed.
    """
    app = QApplication.instance()
    if app is None or AppFilter.paused:
        yield
        return
    filters = [
        child
        for child in app.children()
        if isinstance(child, AppFilter) and child.active
    ]
    for each in filters:
        app.removeEventFilter(each)
    AppFilter.paused = True
    try:
        yield
    finally:
        AppFilter.paused = False
        for each in filters:
            if each.active:
                app.installEventFilter(each)
