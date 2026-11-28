"""Physical monitor rectangles from Win32.

Qt reports monitor sizes in whole logical pixels, so multiplying back by a
fractional scale can be a pixel off (1029 * 1.75 = 1801 rows on an 1800-row
panel). Windows knows the real rectangle.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
from collections.abc import Callable
from typing import Any, Final

from verdiclip.geometry import Rect

_MONITOR_DEFAULTTONULL: Final = 0
_DPI_AWARENESS_PER_MONITOR_AWARE: Final = 2


class _MonitorInfo(ctypes.Structure):
    _fields_ = (
        ("cbSize", ctypes.wintypes.DWORD),
        ("rcMonitor", ctypes.wintypes.RECT),
        ("rcWork", ctypes.wintypes.RECT),
        ("dwFlags", ctypes.wintypes.DWORD),
    )


class MonitorBounds:
    """Look up the physical rectangle of the monitor at a point."""

    def __init__(
        self,
        monitor_from_point: Callable[[Any, int], int] | None = None,
        get_monitor_info: Callable[[int, Any], int] | None = None,
    ) -> None:
        """Bind MonitorFromPoint and GetMonitorInfoW, or use the ones given."""
        self._from_point: Callable[[Any, int], int]
        self._info: Callable[[int, Any], int]
        if monitor_from_point is not None and get_monitor_info is not None:
            self._from_point, self._info = monitor_from_point, get_monitor_info
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        from_point = user32.MonitorFromPoint
        from_point.argtypes = [ctypes.wintypes.POINT, ctypes.wintypes.DWORD]
        from_point.restype = ctypes.wintypes.HMONITOR
        info = user32.GetMonitorInfoW
        info.argtypes = [ctypes.wintypes.HMONITOR, ctypes.POINTER(_MonitorInfo)]
        info.restype = ctypes.wintypes.BOOL
        self._from_point, self._info = from_point, info

    def at(self, x: int, y: int) -> Rect | None:
        """Return the physical rectangle of the monitor showing ``(x, y)``."""
        handle = self._from_point(ctypes.wintypes.POINT(x, y), _MONITOR_DEFAULTTONULL)
        if not handle:
            return None
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(_MonitorInfo)
        if not self._info(handle, ctypes.byref(info)):
            return None
        r = info.rcMonitor
        return Rect(r.left, r.top, r.right - r.left, r.bottom - r.top)


def per_monitor_dpi_aware(
    awareness: Callable[[], int] | None = None,
) -> bool:
    """Return True if this thread sees physical, per-monitor coordinates.

    Only then do Win32 positions and monitor rectangles match Qt's monitors.
    """
    if awareness is None:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            context = user32.GetThreadDpiAwarenessContext
            context.restype = ctypes.c_void_p
            from_context = user32.GetAwarenessFromDpiAwarenessContext
            from_context.argtypes = [ctypes.c_void_p]
            from_context.restype = ctypes.c_int
        except (OSError, AttributeError):  # Not Windows 10 1607+
            return False

        def awareness() -> int:
            return int(from_context(context()))

    return awareness() == _DPI_AWARENESS_PER_MONITOR_AWARE


def native_monitor_bounds(platform_name: str) -> MonitorBounds | None:
    """Return the Win32 lookup on Qt's Windows platform, else None."""
    if (
        sys.platform != "win32"
        or platform_name != "windows"
        or not per_monitor_dpi_aware()
    ):
        return None
    try:
        return MonitorBounds()
    except (OSError, AttributeError):
        return None
