"""The open video windows."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QIcon

if TYPE_CHECKING:
    from verdiclip.video.player import PlaybackDevices
    from verdiclip.video.window import VideoWindow


class VideoWindows(QObject):
    """Opens one window per video and keeps track of them."""

    open_requested = Signal(object)  # Path: a file dropped on a video window
    emptied = Signal()  # The last window closed

    def __init__(self, icon: QIcon, devices: PlaybackDevices | None) -> None:
        super().__init__()
        self._icon, self._devices = icon, devices
        self._windows: list[VideoWindow] = []

    @property
    def windows(self) -> tuple[VideoWindow, ...]:
        """Return the open windows."""
        return tuple(self._windows)

    def open(self, path: Path) -> VideoWindow:
        """Show ``path``, in the window it already has if there is one.

        Raises:
            VideoError: If it isn't a video that can be played.
            ImportError: If Windows blocks the video libraries.
        """
        window = next((w for w in self._windows if _same(w.path, path)), None)
        if window is None:
            # Loading FFmpeg takes time and memory that screenshots never need
            from verdiclip.video.window import VideoWindow  # noqa: PLC0415

            window = VideoWindow(path, self._devices)
            window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            window.setWindowIcon(self._icon)
            window.closed.connect(self._forget(window))
            window.open_requested.connect(self.open_requested)
            self._windows.append(window)
        if window.isMinimized():
            window.showNormal()
        window.show()
        window.raise_()
        window.activateWindow()
        return window

    def _forget(self, window: VideoWindow) -> Callable[[], None]:
        def forget() -> None:
            self._windows.remove(window)
            if not self._windows:
                self.emptied.emit()

        return forget

    def close_all(self) -> bool:
        """Close every window; False if one stayed open to keep edits."""
        return all(window.close() for window in self.windows)

    def shutdown(self) -> None:
        """Stop all work without asking."""
        for window in self.windows:
            window.abandon()
            window.hide()
            window.deleteLater()
        self._windows.clear()


def _same(one: Path, other: Path) -> bool:
    try:
        return one.samefile(other)
    except OSError:
        return one == other
