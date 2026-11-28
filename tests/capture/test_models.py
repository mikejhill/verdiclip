"""Test screen coordinate conversion across scales and desktop origins."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from verdiclip.capture import models
from verdiclip.capture.models import ScreenGeometry, ScreenLayout
from verdiclip.geometry import Point, Rect


class TestScreenGeometry:
    """Physical and logical screen mappings."""

    @pytest.mark.parametrize(
        "scale", [1.0, 1.5, 2.0], ids=["100-percent", "150-percent", "200-percent"]
    )
    @pytest.mark.parametrize(
        "origin",
        [Point(0, 0), Point(-1200, -600), Point(100, -300)],
        ids=["primary", "negative", "mixed"],
    )
    def test_round_trip(self, scale: float, origin: Point) -> None:
        """Mapping preserves widget-local coordinates at every supported DPI."""
        screen = ScreenGeometry(
            "test",
            Rect(origin.x, origin.y, 800, 600),
            Rect(origin.x, origin.y, 800 * scale, 600 * scale),
            scale,
        )
        local = Point(123, 234)

        physical = screen.to_physical(local)

        assert physical == origin + local.scaled(scale)
        assert screen.to_local(physical) == local
        assert screen.local_rect(
            Rect(physical.x, physical.y, 20 * scale, 30 * scale)
        ) == Rect(123, 234, 20, 30)

    def test_from_screen(
        self, qapp: QApplication, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without a native size, Qt's size is scaled; the origin maps to zero."""
        assert qapp is not None
        monkeypatch.setattr(models, "native_monitor_bounds", lambda _: None)
        screen = QGuiApplication.primaryScreen()
        assert screen is not None

        geometry = ScreenGeometry.from_screen(screen)

        assert geometry.to_local(geometry.physical.top_left) == Point(0, 0)
        assert geometry.name == screen.name()
        assert geometry.physical.width == round(
            screen.geometry().width() * screen.devicePixelRatio()
        )


class _Lookup:
    def __init__(self, rect: Rect | None) -> None:
        self.rect = rect

    def at(self, x: int, y: int) -> Rect | None:
        del x, y
        return self.rect


class TestNativeMonitorBounds:
    """Windows' real monitor size replaces Qt's rounded one."""

    def test_native_size_wins_when_its_origin_matches(
        self, qapp: QApplication, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An 1800-row panel stays 1800 rows, not 1029 * 1.75 = 1801."""
        assert qapp is not None
        screen = QGuiApplication.primaryScreen()
        assert screen is not None
        geo = screen.geometry()
        native = Rect(geo.x(), geo.y(), 2880, 1800)
        monkeypatch.setattr(models, "native_monitor_bounds", lambda _: _Lookup(native))

        assert ScreenGeometry.from_screen(screen).physical == native

    @pytest.mark.parametrize("found", [None, Rect(-5000, -5000, 10, 10)])
    def test_rounded_size_without_a_matching_native_monitor(
        self, qapp: QApplication, monkeypatch: pytest.MonkeyPatch, found: Rect | None
    ) -> None:
        """No native monitor, or one elsewhere, keeps Qt's own size."""
        assert qapp is not None
        screen = QGuiApplication.primaryScreen()
        assert screen is not None
        monkeypatch.setattr(models, "native_monitor_bounds", lambda _: _Lookup(found))
        geo = screen.geometry()

        physical = ScreenGeometry.from_screen(screen).physical

        assert physical.width == round(geo.width() * screen.devicePixelRatio())


class TestScreenLayout:
    """Current attached screen descriptions."""

    def test_current(self, qapp: QApplication) -> None:
        """Current layout describes each screen reported by Qt."""
        assert qapp is not None

        layout = ScreenLayout.current()

        assert layout == [
            ScreenGeometry.from_screen(screen) for screen in QGuiApplication.screens()
        ]
