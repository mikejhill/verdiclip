"""Where the Windows touch keyboard covers the screen."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import sys
from functools import cache
from typing import Final

from verdiclip.geometry import Rect
from verdiclip.platform.com import ComObject

logger = logging.getLogger(__name__)

_CLSID_FRAMEWORK_INPUT_PANE: Final = "d5120aa3-46ba-44c5-822d-ca8092c1fc72"
_IID_FRAMEWORK_INPUT_PANE: Final = "5752238b-24f0-495a-82f1-2fd593056796"
_LOCATION: Final = 6


class TouchKeyboard:
    """Ask Windows for the touch keyboard's place, from the GUI thread.

    Qt's own ``QInputMethod.keyboardRectangle`` looks for the keyboard window
    of older Windows versions, which newer ones keep hidden.
    """

    def __init__(self) -> None:
        self._pane: ComObject | None = None
        self._warned = False

    def area(self) -> Rect | None:
        """Return the physical screen area covered, or None while it is hidden."""
        if sys.platform != "win32":
            return None
        covered = ctypes.wintypes.RECT()
        try:
            if self._pane is None:
                self._pane = ComObject.create(
                    _CLSID_FRAMEWORK_INPUT_PANE, _IID_FRAMEWORK_INPUT_PANE
                )
            self._pane.call(
                _LOCATION,
                (ctypes.POINTER(ctypes.wintypes.RECT),),
                ctypes.byref(covered),
            )
        except OSError:
            if self._pane is not None:  # Start afresh next time
                self._pane.release()
                self._pane = None
            if not self._warned:
                self._warned = True
                logger.warning("Cannot locate the touch keyboard", exc_info=True)
            return None
        if covered.right <= covered.left or covered.bottom <= covered.top:
            return None
        return Rect(
            covered.left,
            covered.top,
            covered.right - covered.left,
            covered.bottom - covered.top,
        )


@cache
def touch_keyboard() -> TouchKeyboard:
    """Return the app's one lookup, so closing a tab leaves no COM object behind."""
    return TouchKeyboard()
