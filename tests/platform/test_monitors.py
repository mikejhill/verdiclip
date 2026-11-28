"""Physical monitor rectangles from Win32."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
from typing import TYPE_CHECKING

import pytest

from verdiclip.geometry import Rect
from verdiclip.platform import monitors
from verdiclip.platform.monitors import MonitorBounds, native_monitor_bounds

if TYPE_CHECKING:
    from _ctypes import _CArgObject


class TestMonitorBounds:
    """The Win32 lookup, with the API stubbed."""

    def test_reads_the_monitor_rectangle(self) -> None:
        """GetMonitorInfoW's rcMonitor becomes the physical rectangle."""
        asked: list[tuple[int, int, int]] = []

        def from_point(point: ctypes.wintypes.POINT, flags: int) -> int:
            asked.append((point.x, point.y, flags))
            return 42

        def info(handle: int, ref: _CArgObject) -> int:
            assert handle == 42
            data = ctypes.cast(ref, ctypes.POINTER(monitors._MonitorInfo)).contents
            assert data.cbSize == ctypes.sizeof(monitors._MonitorInfo)
            data.rcMonitor = ctypes.wintypes.RECT(-1920, 0, 960, 1800)
            return 1

        assert MonitorBounds(from_point, info).at(-5, 7) == Rect(-1920, 0, 2880, 1800)
        assert asked == [(-5, 7, 0)]

    def test_no_monitor_or_no_info_is_none(self) -> None:
        """A point on no monitor, or a refused lookup, gives no rectangle."""
        assert MonitorBounds(lambda _p, _f: 0, lambda _h, _r: 1).at(0, 0) is None
        assert MonitorBounds(lambda _p, _f: 7, lambda _h, _r: 0).at(0, 0) is None


class TestNativeMonitorBounds:
    """Which platforms get the native lookup."""

    def test_only_qt_windows_platform_on_windows(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Offscreen tests and other systems keep Qt's sizes."""
        monkeypatch.setattr(monitors.sys, "platform", "linux")
        assert native_monitor_bounds("windows") is None
        monkeypatch.setattr(monitors.sys, "platform", "win32")
        assert native_monitor_bounds("offscreen") is None

    def test_a_missing_user32_is_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A failed binding falls back to Qt's sizes."""

        def broken() -> MonitorBounds:
            raise OSError

        monkeypatch.setattr(monitors.sys, "platform", "win32")
        monkeypatch.setattr(monitors, "per_monitor_dpi_aware", lambda: True)
        monkeypatch.setattr(monitors, "MonitorBounds", broken)
        assert native_monitor_bounds("windows") is None

    def test_needs_per_monitor_dpi_awareness(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A DPI-virtualized thread gets virtual rectangles, so none are used."""
        monkeypatch.setattr(monitors.sys, "platform", "win32")
        monkeypatch.setattr(monitors, "per_monitor_dpi_aware", lambda: False)
        assert native_monitor_bounds("windows") is None

    @pytest.mark.parametrize(("level", "aware"), [(2, True), (1, False), (0, False)])
    def test_per_monitor_awareness_level(self, level: int, aware: bool) -> None:  # noqa: FBT001
        """Only DPI_AWARENESS_PER_MONITOR_AWARE (2) counts."""
        assert monitors.per_monitor_dpi_aware(lambda: level) is aware

    def test_awareness_without_the_api_is_false(self) -> None:
        """Off Windows (or before Windows 10 1607) the check says no."""
        if sys.platform == "win32":
            assert isinstance(monitors.per_monitor_dpi_aware(), bool)
        else:
            assert monitors.per_monitor_dpi_aware() is False

    @pytest.mark.skipif(sys.platform != "win32", reason="Win32 monitors")
    def test_the_real_binding_answers(self) -> None:
        """On Windows the lookup binds and answers for the primary monitor."""
        bounds = monitors.MonitorBounds().at(0, 0)
        assert bounds is None or bounds.width > 0
