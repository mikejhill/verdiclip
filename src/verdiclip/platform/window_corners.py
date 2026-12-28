"""Ask Windows 11 to round the corners of a borderless window."""

from __future__ import annotations

import ctypes
import logging
import sys
from typing import Final

logger = logging.getLogger(__name__)

_CORNER_PREFERENCE: Final = 33  # DWMWA_WINDOW_CORNER_PREFERENCE
_ROUND_SMALL: Final = 3  # DWMWCP_ROUNDSMALL, what Windows' own menus use


def round_corners(window: int) -> bool:
    """Round ``window`` (an HWND) and return whether Windows did.

    Windows 10 has no such setting; its menus are square anyway.
    """
    if sys.platform != "win32":
        return False
    value = ctypes.c_int(_ROUND_SMALL)
    result = ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(
        ctypes.c_void_p(window),
        ctypes.c_uint(_CORNER_PREFERENCE),
        ctypes.byref(value),
        ctypes.c_uint(ctypes.sizeof(value)),
    )
    if result != 0:
        logger.debug("Windows kept square corners: 0x%08x", result & 0xFFFFFFFF)
    return bool(result == 0)
