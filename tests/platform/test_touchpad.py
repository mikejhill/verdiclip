"""Direct Manipulation, as far as it goes without fingers."""

from __future__ import annotations

import sys

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from verdiclip.platform import touchpad
from verdiclip.platform.touchpad import (
    NativeViewport,
    Status,
    TouchpadGestures,
    Transform,
    is_touchpad,
    touchpad_gestures,
)


def test_other_platforms_have_no_gestures(qtbot: QtBot) -> None:
    """Offscreen windows have nothing to attach to."""
    window = QWidget()
    qtbot.addWidget(window)
    if QGuiApplication.platformName() != "windows":
        assert touchpad_gestures(window) is None


@pytest.mark.parametrize("works", [True, False])
def test_windows_without_direct_manipulation_uses_the_wheel(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    works: bool,  # noqa: FBT001 - test case
) -> None:
    """A refusal is logged, not raised."""

    class Viewport:
        def __init__(self, _window: int) -> None:
            if not works:
                raise OSError

    monkeypatch.setattr(
        QGuiApplication, "platformName", staticmethod(lambda: "windows")
    )
    monkeypatch.setattr(touchpad, "NativeViewport", Viewport)
    window = QWidget()
    qtbot.addWidget(window)
    gestures = touchpad_gestures(window)
    assert isinstance(gestures, TouchpadGestures) is works


def test_a_pan_is_not_held_to_one_axis(monkeypatch: pytest.MonkeyPatch) -> None:
    """Direct Manipulation is asked for both axes and no rails."""
    configured: list[int] = []

    class Com:
        """Accepts every call."""

        @classmethod
        def create(cls, *_ids: str) -> Com:
            return cls()

        def obtain(self, *_args: object) -> Com:
            return self

        def call(self, slot: int, _types: object, *args: int) -> None:
            if slot == 22:  # ActivateConfiguration
                configured.append(args[0])

        def release(self) -> None:
            pass

    monkeypatch.setattr(touchpad, "ComObject", Com)
    NativeViewport(0).close()
    (flags,) = configured
    both_axes, rails = 0x2 | 0x4, 0x100 | 0x200
    assert flags & both_axes == both_axes
    assert not flags & rails


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Direct Manipulation")
def test_native_viewport_runs_frames() -> None:
    """Windows accepts every call; with no fingers nothing moves."""
    import ctypes  # noqa: PLC0415

    ctypes.OleDLL("ole32").CoInitialize(None)
    try:
        # A native window even under Qt's offscreen platform
        user32 = ctypes.WinDLL("user32")
        user32.CreateWindowExW.restype = ctypes.c_void_p
        handle = user32.CreateWindowExW(
            0, "STATIC", "touchpad", 0, 0, 0, 200, 200, None, None, None, None
        )
        assert handle
        viewport = NativeViewport(handle)
        for _ in range(3):
            status, transform = viewport.advance()
        assert status in {Status.ENABLED, Status.READY}
        assert transform == Transform()
        viewport.rewind()
        viewport.stop()
        viewport.close()
        viewport.close()
        user32.DestroyWindow(ctypes.c_void_p(handle))
        assert not is_touchpad(0)
    finally:
        ctypes.OleDLL("ole32").CoUninitialize()
