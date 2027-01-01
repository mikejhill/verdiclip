"""Read and move the mouse pointer in physical desktop pixels.

Qt reports and sets the pointer in whole logical pixels. At a fractional
scale such as 175% one logical pixel spans 1.75 physical ones, so stepping the
pointer through Qt skips or repeats physical pixels, and a logical position
just past a monitor's edge lands on no monitor and is taken as physical.
On Windows the pointer is read and moved natively instead; Qt is the fallback.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import math
import sys
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from PySide6.QtCore import QPoint
from PySide6.QtGui import QCursor, QGuiApplication

from verdiclip.capture.models import ScreenGeometry
from verdiclip.geometry import Point, Rect
from verdiclip.platform.monitors import per_monitor_dpi_aware


class PointerControl(Protocol):
    """The system pointer, in physical desktop pixels."""

    def position(self) -> Point | None:
        """Return the pointer position, or None if it cannot be read."""

    def move(self, physical: Point) -> bool:
        """Put the pointer on the physical pixel ``physical``; False if refused."""

    def holds(self, physical: Point) -> bool:
        """Return True if the pointer is still where ``move(physical)`` put it."""


def _pixel_range(area: Rect) -> Rect:
    """Return the last pixel column and row ``area`` covers, as its right/bottom."""
    return Rect(area.left, area.top, max(area.width - 1, 0), max(area.height - 1, 0))


def _clamp_into(point: Point, area: Rect) -> Point:
    """Return the pixel of ``area`` nearest to ``point``."""
    pixels = _pixel_range(area)
    return Point(
        min(max(point.x, pixels.left), pixels.right),
        min(max(point.y, pixels.top), pixels.bottom),
    )


def _on(area: Rect, point: Point) -> bool:
    """Return True if ``point`` is on ``area`` (right and bottom edges excluded)."""
    return area.left <= point.x < area.right and area.top <= point.y < area.bottom


def pixel_of(physical: Point) -> Point:
    """Return the whole physical pixel under ``physical``.

    Positions mapped back from logical coordinates carry float error, such as
    1068.9999999 for pixel 1069, so they are snapped before flooring.
    """
    return Point(math.floor(round(physical.x, 6)), math.floor(round(physical.y, 6)))


def pixels_between(a: Point, b: Point) -> Rect:
    """Return the area from the pixel under ``a`` to the one under ``b``.

    Both pixels are part of it, whichever way the drag went.
    """
    first, last = pixel_of(a), pixel_of(b)
    return Rect(
        min(first.x, last.x),
        min(first.y, last.y),
        abs(last.x - first.x) + 1,
        abs(last.y - first.y) + 1,
    )


def step(current: Point, delta: Point, screens: Sequence[ScreenGeometry]) -> Point:
    """Return the pixel ``delta`` physical pixels from ``current``.

    A step onto another monitor crosses over; a step off every monitor stops
    at the edge of the monitor the pointer is on.
    """
    start = pixel_of(current)
    target = start + delta
    if not screens or any(_on(s.physical, target) for s in screens):
        return target
    home = next((s for s in screens if _on(s.physical, start)), None)
    if home is None:
        home = min(
            screens,
            key=lambda s: _clamp_into(start, s.physical).distance_to(start),
        )
    return _clamp_into(target, home.physical)


def to_logical(physical: Point, screens: Sequence[ScreenGeometry]) -> QPoint:
    """Map a physical pixel to the whole logical pixel Qt uses for it.

    The result stays on the monitor holding the pixel, so Qt never sees a
    position beyond the monitor's logical edge.
    """
    screen = next((s for s in screens if _on(s.physical, physical)), None)
    if screen is None:
        screen = min(
            screens,
            key=lambda s: _clamp_into(physical, s.physical).distance_to(physical),
        )
        physical = _clamp_into(physical, screen.physical)
    local = screen.to_local(physical)

    def nearest(offset: float, target: float) -> int:
        """Pick the whole logical offset whose physical position is nearest."""
        low = math.floor(round(offset, 6))
        return min((low, low + 1), key=lambda v: abs(v * screen.scale - target))

    logical = Point(
        screen.logical.x + nearest(local.x, physical.x - screen.physical.x),
        screen.logical.y + nearest(local.y, physical.y - screen.physical.y),
    )
    snapped = _clamp_into(logical, screen.logical)
    return QPoint(int(snapped.x), int(snapped.y))


class QtPointer:
    """The pointer through Qt, used where no native pointer API is available."""

    def __init__(self, screens: Callable[[], Sequence[ScreenGeometry]]) -> None:
        """Map positions with the monitors ``screens`` returns."""
        self._screens = screens

    def position(self) -> Point | None:
        """Return None: Qt's whole logical pixels are too coarse to step from."""
        return None

    def move(self, physical: Point) -> bool:
        """Move to the logical pixel holding ``physical``."""
        screens = self._screens()
        if not screens:
            return False
        logical = to_logical(physical, screens)
        QCursor.setPos(logical)
        return QCursor.pos() == logical  # Confinement can refuse the warp

    def holds(self, physical: Point) -> bool:
        """Return True if Qt's cursor is on the logical pixel for ``physical``."""
        screens = self._screens()
        return bool(screens) and QCursor.pos() == to_logical(physical, screens)


class Win32Pointer:
    """The pointer through Win32, in physical pixels (per-monitor DPI aware)."""

    def __init__(
        self,
        get_cursor_pos: Callable[[Any], int] | None = None,
        set_cursor_pos: Callable[[int, int], int] | None = None,
    ) -> None:
        """Bind Get/SetPhysicalCursorPos, or use the ones given (tests)."""
        self._get: Callable[[Any], int]
        self._set: Callable[[int, int], int]
        if get_cursor_pos is not None and set_cursor_pos is not None:
            self._get, self._set = get_cursor_pos, set_cursor_pos
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        # The Physical variants never see DPI-virtualized coordinates
        native_get = user32.GetPhysicalCursorPos
        native_get.argtypes = [ctypes.POINTER(ctypes.wintypes.POINT)]
        native_get.restype = ctypes.wintypes.BOOL
        native_set = user32.SetPhysicalCursorPos
        native_set.argtypes = [ctypes.c_int, ctypes.c_int]
        native_set.restype = ctypes.wintypes.BOOL
        self._get, self._set = native_get, native_set

    def position(self) -> Point | None:
        """Return the pointer's physical position, or None if Windows refuses."""
        point = ctypes.wintypes.POINT()
        if not self._get(ctypes.byref(point)):
            return None
        return Point(point.x, point.y)

    def move(self, physical: Point) -> bool:
        """Put the pointer on ``physical``; False if Windows refuses."""
        return bool(self._set(int(physical.x), int(physical.y)))

    def holds(self, physical: Point) -> bool:
        """Return True if the pointer is on ``physical``."""
        return self.position() == physical


def system_pointer(screens: Callable[[], Sequence[ScreenGeometry]]) -> PointerControl:
    """Return the native pointer on Windows, else the Qt one.

    Qt's offscreen platform (tests) keeps its own pointer, and a thread that is
    not per-monitor DPI aware sees other coordinates than Qt's monitors, so
    both get the Qt one.
    """
    if (
        sys.platform == "win32"
        and QGuiApplication.platformName() == "windows"
        and per_monitor_dpi_aware()
    ):
        try:
            return Win32Pointer()
        except (OSError, AttributeError):
            pass
    return QtPointer(screens)
