"""Copying the screen with GDI, over pretend Windows functions."""

from __future__ import annotations

import ctypes
from collections.abc import Callable
from typing import Any

import pytest

from verdiclip.exceptions import PlatformError
from verdiclip.geometry import Rect
from verdiclip.platform.screen_grabber import GdiScreenGrabber

AREA = Rect(100, 50, 6, 4)
ROW = 8


class FakeGdi:
    """Answers each Windows function and remembers the calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.answers: dict[str, object] = {}
        self.memory = (ctypes.c_ubyte * (ROW * 4 * 4))()
        self.pointer = (110, 60)
        self.pointer_width = 32
        self.color_pointer = True
        self.monitor_pointer = 48

    def __call__(self, name: str, *args: Any) -> object:  # noqa: ANN401 - Win32
        """Act like Windows function ``name``."""
        self.calls.append((name, args))
        if name in self.answers:
            return self.answers[name]
        act: Callable[..., object] | None = getattr(self, f"_{name}", None)
        return 1 if act is None else act(*args)

    def _CreateDIBSection(self, *args: Any) -> int:  # noqa: ANN401, N802
        args[3]._obj.value = ctypes.addressof(self.memory)
        return 7

    def _BitBlt(self, *_args: object) -> int:  # noqa: N802
        self.memory[0] = 200
        return 1

    def _GetCursorInfo(self, info: Any) -> int:  # noqa: ANN401, N802
        info._obj.flags = 1
        info._obj.hCursor = 5
        info._obj.ptScreenPos.x, info._obj.ptScreenPos.y = self.pointer
        return 1

    def _GetIconInfo(self, _cursor: object, icon: Any) -> int:  # noqa: ANN401, N802
        icon._obj.xHotspot, icon._obj.yHotspot = 4, 8
        icon._obj.hbmMask = 11
        icon._obj.hbmColor = 12 if self.color_pointer else None
        return 1

    def _GetObjectW(self, _handle: object, _size: int, bitmap: Any) -> int:  # noqa: ANN401, N802
        bitmap._obj.bmWidth = self.pointer_width
        bitmap._obj.bmHeight = self.pointer_width * (1 if self.color_pointer else 2)
        return 1

    def _GetSystemMetricsForDpi(self, *_args: object) -> int:  # noqa: N802
        return self.monitor_pointer

    def named(self, name: str) -> list[tuple[Any, ...]]:
        """Return the arguments of each call to ``name``."""
        return [args for called, args in self.calls if called == name]


@pytest.fixture
def gdi() -> FakeGdi:
    """Return pretend Windows functions."""
    return FakeGdi()


def test_copies_the_area_and_frees_everything(gdi: FakeGdi) -> None:
    """The result is the bitmap's memory, rows padded as asked."""
    grabber = GdiScreenGrabber(AREA, ROW, show_pointer=False, gdi=gdi)

    pixels = grabber.grab()
    grabber.close()

    assert pixels is not None
    assert len(pixels) == ROW * 4 * 4
    assert pixels[0] == 200
    assert gdi.named("BitBlt")[0][3:5] == (6, 4)
    assert gdi.named("BitBlt")[0][6:8] == (100, 50)
    assert len(gdi.named("ReleaseDC")) == 1
    assert gdi.named("DrawIconEx") == []
    assert gdi.named("DeleteObject") == [(7,)]
    assert len(gdi.named("DeleteDC")) == 1


@pytest.mark.parametrize("function", ["GetDC", "BitBlt"])
def test_a_locked_desktop_gives_nothing(gdi: FakeGdi, function: str) -> None:
    """Windows refuses while locked; that isn't an error."""
    gdi.answers[function] = 0

    assert GdiScreenGrabber(AREA, ROW, show_pointer=True, gdi=gdi).grab() is None
    assert gdi.named("GetCursorInfo") == []


def test_no_memory_is_an_error(gdi: FakeGdi) -> None:
    """Without a bitmap there is nothing to record into."""
    gdi.answers["CreateDIBSection"] = 0

    with pytest.raises(PlatformError, match="no memory"):
        GdiScreenGrabber(AREA, ROW, show_pointer=True, gdi=gdi)
    assert len(gdi.named("DeleteDC")) == 1


@pytest.mark.parametrize("color", [True, False], ids=["color", "black-and-white"])
def test_pointer_is_drawn_where_it_points(
    gdi: FakeGdi,
    color: bool,  # noqa: FBT001 - test parameter
) -> None:
    """It is as large as the monitor's scaling shows it, hot spot on target."""
    gdi.color_pointer = color
    GdiScreenGrabber(AREA, ROW, show_pointer=True, gdi=gdi).grab()

    _, x, y, cursor, width, height, *_ = gdi.named("DrawIconEx")[0]
    # 32 px drawn at 48: the hot spot (4, 8) lands at (6, 12)
    assert (x, y) == (110 - 100 - 6, 60 - 50 - 12)
    assert (cursor, width, height) == (5, 48, 48)
    assert gdi.named("DeleteObject") == ([(12,), (11,)] if color else [(11,)])


@pytest.mark.parametrize("function", ["GetCursorInfo", "GetIconInfo"])
def test_no_pointer_to_draw(gdi: FakeGdi, function: str) -> None:
    """A hidden pointer is left out; the picture is still good."""
    gdi.answers[function] = 0

    assert GdiScreenGrabber(AREA, ROW, show_pointer=True, gdi=gdi).grab() is not None
    assert gdi.named("DrawIconEx") == []


def test_odd_pointers_are_skipped(
    gdi: FakeGdi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither a hidden pointer nor one without a picture is drawn."""
    grabber = GdiScreenGrabber(AREA, ROW, show_pointer=True, gdi=gdi)
    gdi.pointer_width = 0
    grabber.grab()
    monkeypatch.setattr(
        gdi, "_GetCursorInfo", lambda _info: 1, raising=True
    )  # Leaves flags at 0: hidden
    grabber.grab()

    assert gdi.named("DrawIconEx") == []
