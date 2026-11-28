"""Give VerdiClip its own identity on the Windows taskbar.

Windows groups taskbar buttons by AppUserModelID. Without an explicit one, a
process inherits an ID derived from its executable, so every ``pythonw.exe``
app shares one button. Setting the ID on the process before it shows a window
gives VerdiClip its own button; stamping the same ID on its shortcuts and its
file-type ProgID keeps pinning, jump lists, and relaunch on that button.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from typing import Final

logger = logging.getLogger(__name__)

# Company.Product form, at most 128 characters, no spaces (MSDN guidance)
APP_USER_MODEL_ID: Final = "VerdiClip.VerdiClip"


def set_process_app_id(app_id: str = APP_USER_MODEL_ID) -> bool:
    """Set this process's AppUserModelID; return whether Windows accepted it.

    Must run before the first window is shown. Other systems have no taskbar
    grouping to fix, so this does nothing there. Failure only costs the
    separate taskbar button, so it is logged rather than raised.
    """
    if sys.platform != "win32":
        return False
    shell32 = ctypes.WinDLL("shell32")
    setter = shell32.SetCurrentProcessExplicitAppUserModelID
    setter.argtypes = (ctypes.c_wchar_p,)
    setter.restype = ctypes.HRESULT
    try:
        setter(app_id)
    except OSError:
        logger.warning("Could not set AppUserModelID %s", app_id, exc_info=True)
        return False
    return True


def process_app_id() -> str | None:
    """Return this process's explicit AppUserModelID, or None when it has none."""
    if sys.platform != "win32":
        return None
    shell32 = ctypes.WinDLL("shell32")
    ole32 = ctypes.WinDLL("ole32")
    getter = shell32.GetCurrentProcessExplicitAppUserModelID
    getter.argtypes = (ctypes.POINTER(ctypes.c_void_p),)
    getter.restype = ctypes.c_long  # E_FAIL when unset is an answer, not an error
    ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
    ole32.CoTaskMemFree.restype = None
    raw = ctypes.c_void_p()
    if getter(ctypes.byref(raw)) < 0 or raw.value is None:
        return None
    try:
        return ctypes.wstring_at(raw)
    finally:
        ole32.CoTaskMemFree(raw)
