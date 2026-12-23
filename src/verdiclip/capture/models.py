"""Capture results and the screen layout they are taken from."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Self

from PySide6.QtGui import QGuiApplication, QImage, QScreen

from verdiclip.capture.gestures import ClickOutput
from verdiclip.geometry import Point, Rect
from verdiclip.platform.monitors import native_monitor_bounds


class CaptureMode(StrEnum):
    """How a capture was taken."""

    REGION = "region"
    WINDOW = "window"
    FULLSCREEN = "fullscreen"


@dataclass(frozen=True, slots=True)
class Capture:
    """A captured image and where it came from.

    ``area`` is in physical virtual-desktop pixels so it can be re-captured.
    """

    image: QImage
    mode: CaptureMode
    area: Rect
    title: str
    taken_at: datetime
    output: ClickOutput = ClickOutput.DEFAULT
    # For an area drawn inside one window, that window's title; ``title``
    # stays "Screenshot" so file names and tabs don't change
    window_title: str = ""
    by_touch: bool = False  # A finger made the selection


def _monitor_bounds(x: int, y: int) -> Rect | None:
    """Return the native physical rectangle of the monitor at ``(x, y)``."""
    lookup = native_monitor_bounds(QGuiApplication.platformName())
    return None if lookup is None else lookup.at(x, y)


@dataclass(frozen=True, slots=True)
class ScreenGeometry:
    """One monitor in both Qt logical and physical pixel coordinates."""

    name: str
    logical: Rect
    physical: Rect
    scale: float

    @classmethod
    def from_screen(cls, screen: QScreen) -> Self:
        """Describe ``screen``.

        Qt on Windows keeps each screen's top-left at its native (physical)
        position and scales only the size. Windows gives the real physical
        size; elsewhere it is logical size * scale, which a fractional scale
        can leave a pixel off.
        """
        geo = screen.geometry()
        scale = screen.devicePixelRatio()
        physical = Rect(
            geo.x(), geo.y(), round(geo.width() * scale), round(geo.height() * scale)
        )
        native = _monitor_bounds(geo.x(), geo.y())
        if native is not None and native.top_left == physical.top_left:
            physical = native
        return cls(
            name=screen.name(),
            logical=Rect(geo.x(), geo.y(), geo.width(), geo.height()),
            physical=physical,
            scale=scale,
        )

    def to_physical(self, local: Point) -> Point:
        """Map a widget-local logical point on this screen to physical pixels."""
        return Point(
            self.physical.x + local.x * self.scale,
            self.physical.y + local.y * self.scale,
        )

    def to_local(self, physical: Point) -> Point:
        """Map a physical point to widget-local logical coordinates."""
        return Point(
            (physical.x - self.physical.x) / self.scale,
            (physical.y - self.physical.y) / self.scale,
        )

    def local_rect(self, physical: Rect) -> Rect:
        """Map a physical rectangle to widget-local logical coordinates."""
        top_left = self.to_local(physical.top_left)
        return Rect(
            top_left.x,
            top_left.y,
            physical.width / self.scale,
            physical.height / self.scale,
        )


class ScreenLayout:
    """The monitors currently attached."""

    @staticmethod
    def current() -> list[ScreenGeometry]:
        """Return every screen known to Qt."""
        return [ScreenGeometry.from_screen(s) for s in QGuiApplication.screens()]

    @staticmethod
    def scale_at(
        point: Point, screens: list[ScreenGeometry] | None = None
    ) -> float | None:
        """Return the display scaling of the monitor at physical ``point``."""
        for screen in ScreenLayout.current() if screens is None else screens:
            if screen.physical.contains(point):
                return screen.scale
        return None
