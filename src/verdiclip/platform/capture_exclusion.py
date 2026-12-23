"""Keep one of VerdiClip's own windows out of screen captures."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
from typing import Final

_WDA_EXCLUDEFROMCAPTURE: Final = 0x11


def exclude_from_capture(handle: int) -> bool:
    """Hide window ``handle`` from captures; return whether Windows agreed.

    Windows before 10 version 2004 cannot do this, and other systems have no
    equivalent.
    """
    if sys.platform != "win32":
        return False
    affinity = ctypes.WinDLL("user32", use_last_error=True).SetWindowDisplayAffinity
    affinity.argtypes = (ctypes.wintypes.HWND, ctypes.wintypes.DWORD)
    affinity.restype = ctypes.wintypes.BOOL
    return bool(affinity(handle, _WDA_EXCLUDEFROMCAPTURE))
