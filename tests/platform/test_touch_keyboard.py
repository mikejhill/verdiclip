"""Finding the touch keyboard."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
from unittest.mock import Mock

import pytest

from verdiclip.geometry import Rect
from verdiclip.platform import touch_keyboard
from verdiclip.platform.touch_keyboard import TouchKeyboard


@pytest.fixture
def pane(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Stand in for the Windows input pane."""
    monkeypatch.setattr(sys, "platform", "win32")
    pane = Mock()
    monkeypatch.setattr(
        touch_keyboard, "ComObject", Mock(create=Mock(return_value=pane))
    )
    return pane


def _places(left: int, top: int, right: int, bottom: int) -> Mock:
    """Return a Location call that reports one rectangle."""

    def call(slot: int, argtypes: object, target: object) -> int:
        del argtypes
        assert slot == 6
        pointer = ctypes.cast(target, ctypes.POINTER(ctypes.wintypes.RECT))  # ty: ignore[invalid-argument-type]
        pointer[0] = ctypes.wintypes.RECT(left, top, right, bottom)
        return 0

    return Mock(side_effect=call)


def test_visible_keyboard_has_an_area(pane: Mock) -> None:
    """The rectangle Windows reports comes back in pixels."""
    pane.call = _places(0, 700, 1920, 1080)
    assert TouchKeyboard().area() == Rect(0, 700, 1920, 380)


def test_hidden_keyboard_has_none(pane: Mock) -> None:
    """Windows reports an empty rectangle while it is hidden."""
    pane.call = _places(0, 0, 0, 0)
    assert TouchKeyboard().area() is None


def test_failure_is_not_repeated(pane: Mock) -> None:
    """A Windows without the interface is asked once, not five times a second."""
    pane.call = Mock(side_effect=OSError("no such interface"))
    keyboard = TouchKeyboard()
    assert keyboard.area() is None
    assert keyboard.area() is None
    pane.call.assert_called_once()


@pytest.mark.skipif(sys.platform == "win32", reason="Other systems only")
def test_other_systems_have_none() -> None:
    """Nothing covers the screen elsewhere."""
    assert TouchKeyboard().area() is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows COM")
@pytest.mark.usefixtures("qapp")
def test_windows_answers(caplog: pytest.LogCaptureFixture) -> None:
    """The real interface answers without an error."""
    TouchKeyboard().area()
    assert "Cannot locate" not in caplog.text
