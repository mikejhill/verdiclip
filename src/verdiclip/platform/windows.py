"""Discover capturable top-level windows in physical screen coordinates."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Final, Protocol

from verdiclip.exceptions import PlatformError
from verdiclip.geometry import Point, Rect

_WS_EX_TOOLWINDOW: Final = 0x00000080
_WS_EX_APPWINDOW: Final = 0x00040000
# Click-through overlays (screen recorders, game overlays) cover nothing
_WS_EX_TRANSPARENT: Final = 0x00000020
_MINIMUM_SIZE: Final = 20
_WS_CAPTION: Final = 0x00C00000
_WS_THICKFRAME: Final = 0x00040000
_VISIBLE_BORDER_THICKNESS: Final = 37  # DWMWA_VISIBLE_FRAME_BORDER_THICKNESS


@dataclass(frozen=True, slots=True)
class WindowInfo:
    """A titled native window and its physical bounds.

    A capture target's bounds leave out the see-through outline Windows 11
    draws around it; a window listed only for what it covers keeps it.
    """

    handle: int
    title: str
    bounds: Rect


class WindowApi(Protocol):
    """Minimal discovery primitives for top-level windows."""

    def enumerate_handles(self) -> list[int]:
        """Return handles in top-to-bottom z-order."""

    def is_visible(self, handle: int) -> bool:
        """Return whether the visibility flag is set."""

    def is_iconic(self, handle: int) -> bool:
        """Return whether the window is minimized."""

    def is_cloaked(self, handle: int) -> bool:
        """Return whether DWM hides the window."""

    def ex_style(self, handle: int) -> int:
        """Return extended style flags."""

    def title(self, handle: int) -> str:
        """Return the window caption."""

    def frame_bounds(self, handle: int) -> Rect:
        """Return physical bounds excluding invisible DWM borders."""

    def border_thickness(self, handle: int) -> int:
        """Return the see-through outline's physical width, or zero."""

    def foreground_handle(self) -> int:
        """Return the foreground handle, or zero."""


class _WindowEnumeration:
    """Collect one synchronous EnumWindows traversal."""

    def __init__(self) -> None:
        """Initialize the ordered callback result."""
        self._handles: list[int] = []

    def collect(self, handle: int, _parameter: int) -> bool:
        """Append each native handle and continue enumeration."""
        self._handles.append(handle)
        return True

    @property
    def handles(self) -> list[int]:
        """Return the collected handles in native order."""
        return self._handles.copy()


class Win32WindowApi:
    """Win32 and DWM discovery with explicit native signatures."""

    def __init__(self) -> None:
        """Load the native libraries and bind their signatures."""
        if sys.platform != "win32":
            msg = "Window discovery requires Windows"
            raise PlatformError(msg)
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        self._callback_type = ctypes.WINFUNCTYPE(
            ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM
        )
        self._user32.EnumWindows.argtypes = [
            self._callback_type,
            ctypes.wintypes.LPARAM,
        ]
        self._user32.EnumWindows.restype = ctypes.wintypes.BOOL
        for name in ("IsWindowVisible", "IsIconic", "IsZoomed"):
            function = getattr(self._user32, name)
            function.argtypes = [ctypes.wintypes.HWND]
            function.restype = ctypes.wintypes.BOOL
        self._user32.GetWindowLongW.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
        self._user32.GetWindowLongW.restype = ctypes.wintypes.LONG
        self._user32.GetWindowTextLengthW.argtypes = [ctypes.wintypes.HWND]
        self._user32.GetWindowTextLengthW.restype = ctypes.c_int
        self._user32.GetWindowTextW.argtypes = [
            ctypes.wintypes.HWND,
            ctypes.wintypes.LPWSTR,
            ctypes.c_int,
        ]
        self._user32.GetWindowTextW.restype = ctypes.c_int
        self._user32.GetWindowRect.argtypes = [
            ctypes.wintypes.HWND,
            ctypes.POINTER(ctypes.wintypes.RECT),
        ]
        self._user32.GetWindowRect.restype = ctypes.wintypes.BOOL
        self._user32.GetForegroundWindow.argtypes = []
        self._user32.GetForegroundWindow.restype = ctypes.wintypes.HWND
        self._dwmapi.DwmGetWindowAttribute.argtypes = [
            ctypes.wintypes.HWND,
            ctypes.wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.wintypes.DWORD,
        ]
        self._dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    def enumerate_handles(self) -> list[int]:
        """Enumerate top-level windows in native z-order."""
        enumeration = _WindowEnumeration()
        callback = self._callback_type(enumeration.collect)
        if not self._user32.EnumWindows(callback, 0):
            msg = "EnumWindows failed"
            raise PlatformError(msg)
        return enumeration.handles

    def is_visible(self, handle: int) -> bool:
        """Return the native visibility flag."""
        return bool(self._user32.IsWindowVisible(handle))

    def is_iconic(self, handle: int) -> bool:
        """Return the native minimized flag."""
        return bool(self._user32.IsIconic(handle))

    def is_cloaked(self, handle: int) -> bool:
        """Exclude cloaked windows and windows whose DWM state is unavailable."""
        cloaked = ctypes.wintypes.DWORD()
        result = self._dwmapi.DwmGetWindowAttribute(
            handle, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
        return bool(result != 0 or cloaked.value)

    def ex_style(self, handle: int) -> int:
        """Return extended styles using their 32-bit Win32 representation."""
        return int(self._user32.GetWindowLongW(handle, -20))

    def title(self, handle: int) -> str:
        """Read the Unicode caption into a correctly sized buffer."""
        length = int(self._user32.GetWindowTextLengthW(handle))
        buffer = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(handle, buffer, len(buffer))
        return str(buffer.value)

    def frame_bounds(self, handle: int) -> Rect:
        """Prefer DWM frame bounds and fall back to GetWindowRect."""
        bounds = ctypes.wintypes.RECT()
        result = self._dwmapi.DwmGetWindowAttribute(
            handle, 9, ctypes.byref(bounds), ctypes.sizeof(bounds)
        )
        if result != 0 and not self._user32.GetWindowRect(handle, ctypes.byref(bounds)):
            msg = f"Could not read frame bounds for window {handle}"
            raise PlatformError(msg)
        return Rect.from_points(
            Point(bounds.left, bounds.top), Point(bounds.right, bounds.bottom)
        )

    def border_thickness(self, handle: int) -> int:
        """Read the outline's width, which Windows 11 scales with the display.

        DWM reports a width for every window, so maximized and frameless
        ones, which have no outline, are ruled out first. Windows 10 doesn't
        know the attribute.
        """
        style = int(self._user32.GetWindowLongW(handle, -16))
        framed = style & _WS_THICKFRAME or style & _WS_CAPTION == _WS_CAPTION
        if not framed or self._user32.IsZoomed(handle):
            return 0
        thickness = ctypes.wintypes.UINT()
        result = self._dwmapi.DwmGetWindowAttribute(
            handle,
            _VISIBLE_BORDER_THICKNESS,
            ctypes.byref(thickness),
            ctypes.sizeof(thickness),
        )
        return int(thickness.value) if result == 0 else 0

    def foreground_handle(self) -> int:
        """Return zero when there is no foreground window."""
        return int(self._user32.GetForegroundWindow() or 0)


class WindowLocator:
    """Select visible capture targets without changing native z-order."""

    def __init__(self, api: WindowApi | None = None) -> None:
        """Store the injected or native window discovery adapter."""
        self._api = api if api is not None else Win32WindowApi()

    def foreground(self) -> WindowInfo | None:
        """Return the foreground capture target if it passes visibility checks."""
        handle = self._api.foreground_handle()
        return self._target(handle) if handle else None

    def visible_windows(
        self, *, exclude: frozenset[int] = frozenset()
    ) -> list[WindowInfo]:
        """Return eligible windows in topmost-first order."""
        windows: list[WindowInfo] = []
        for handle in self._api.enumerate_handles():
            if handle in exclude:
                continue
            info = self._target(handle)
            if info is not None:
                windows.append(info)
        return windows

    def stacked_windows(self) -> list[WindowInfo]:
        """Return every window that covers the screen, topmost first.

        Unlike ``visible_windows`` this keeps untitled and tool windows, with
        an empty title, so they hide the windows below them.
        """
        windows: list[WindowInfo] = []
        for handle in self._api.enumerate_handles():
            info = self._window_info(handle)
            if info is None:
                info = self._covering(handle)
            if info is not None:
                windows.append(info)
        return windows

    def _target(self, handle: int) -> WindowInfo | None:
        """Return a capturable window without its see-through outline.

        The outline lets whatever is behind the window show along its edges.
        """
        info = self._window_info(handle)
        if info is None:
            return None
        border = self._api.border_thickness(handle)
        return replace(info, bounds=info.bounds.adjusted(-border))

    def _covering(self, handle: int) -> WindowInfo | None:
        """Return a visible non-target window as an untitled cover, if any.

        Any nonempty window counts, however small: a 100x19 tooltip still
        covers pixels. Click-through windows are skipped because they are
        nearly always mostly transparent overlays (dimmers, game and
        recording HUDs) that would otherwise hide every title on screen.
        """
        if (
            not self._api.is_visible(handle)
            or self._api.is_iconic(handle)
            or self._api.is_cloaked(handle)
            or self._api.ex_style(handle) & _WS_EX_TRANSPARENT
        ):
            return None
        try:
            bounds = self._api.frame_bounds(handle)
        except PlatformError:
            return None
        if bounds.is_empty:
            return None
        return WindowInfo(handle, "", bounds)

    def _window_info(self, handle: int) -> WindowInfo | None:
        """Reject hidden, untitled, auxiliary, and tiny windows."""
        if (
            not self._api.is_visible(handle)
            or self._api.is_iconic(handle)
            or self._api.is_cloaked(handle)
        ):
            return None
        style = self._api.ex_style(handle)
        if style & _WS_EX_TOOLWINDOW and not style & _WS_EX_APPWINDOW:
            return None
        title = self._api.title(handle)
        if not title:
            return None
        bounds = self._api.frame_bounds(handle)
        if bounds.width < _MINIMUM_SIZE or bounds.height < _MINIMUM_SIZE:
            return None
        return WindowInfo(handle, title, bounds)

    @staticmethod
    def window_at(point: Point, windows: Sequence[WindowInfo]) -> WindowInfo | None:
        """Return the first containing window from a topmost-first sequence."""
        return next(
            (window for window in windows if window.bounds.contains(point)), None
        )


_SW_RESTORE: Final = 9
_WM_NULL: Final = 0x0000
_WM_CANCELMODE: Final = 0x001F
_SMTO_ABORTIFHUNG: Final = 0x0002
_ANSWER_TIMEOUT_MS: Final = 100


class _GuiThreadInfo(ctypes.Structure):
    """GUITHREADINFO: what owns input on the foreground thread."""

    _fields_ = (
        ("cbSize", ctypes.wintypes.DWORD),
        ("flags", ctypes.wintypes.DWORD),
        ("hwndActive", ctypes.wintypes.HWND),
        ("hwndFocus", ctypes.wintypes.HWND),
        ("hwndCapture", ctypes.wintypes.HWND),
        ("hwndMenuOwner", ctypes.wintypes.HWND),
        ("hwndMoveSize", ctypes.wintypes.HWND),
        ("hwndCaret", ctypes.wintypes.HWND),
        ("rcCaret", ctypes.wintypes.RECT),
    )


def _close_foreground_menu(
    user32: ctypes.CDLL, foreground: int
) -> bool:  # pragma: no cover - Windows desktop
    """Close a menu open in the foreground app, which holds on to the keyboard.

    WM_CANCELMODE is what Windows itself sends to end a menu; without a menu,
    an empty message checks that the app is listening.

    Returns:
        Whether the app answered in time, so its input can be shared safely.
    """
    user32.GetGUIThreadInfo.argtypes = [
        ctypes.wintypes.DWORD,
        ctypes.POINTER(_GuiThreadInfo),
    ]
    user32.SendMessageTimeoutW.argtypes = [
        ctypes.wintypes.HWND,
        ctypes.wintypes.UINT,
        ctypes.wintypes.WPARAM,
        ctypes.wintypes.LPARAM,
        ctypes.wintypes.UINT,
        ctypes.wintypes.UINT,
        ctypes.c_void_p,
    ]
    info = _GuiThreadInfo(cbSize=ctypes.sizeof(_GuiThreadInfo))
    found = user32.GetGUIThreadInfo(0, ctypes.byref(info))
    menu_owner = info.hwndMenuOwner if found else None
    return bool(
        user32.SendMessageTimeoutW(
            menu_owner or foreground,
            _WM_CANCELMODE if menu_owner else _WM_NULL,
            0,
            0,
            _SMTO_ABORTIFHUNG,
            _ANSWER_TIMEOUT_MS,
            None,
        )
    )


def bring_to_front(handle: int) -> bool:  # pragma: no cover - Windows desktop
    """Raise ``handle`` above other windows and give it focus, best effort.

    Windows refuses to move focus while another app has a menu open, so that
    menu is closed first. It also only lets the foreground process hand out
    focus, so this joins the foreground thread's input queue for the moment it
    asks.

    Returns:
        Whether ``handle`` is the foreground window afterwards.
    """
    if sys.platform != "win32":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    hwnd = ctypes.wintypes.HWND
    user32.GetForegroundWindow.restype = hwnd
    user32.GetWindowThreadProcessId.argtypes = [hwnd, ctypes.c_void_p]
    user32.GetWindowThreadProcessId.restype = ctypes.wintypes.DWORD
    user32.AttachThreadInput.argtypes = [
        ctypes.wintypes.DWORD,
        ctypes.wintypes.DWORD,
        ctypes.wintypes.BOOL,
    ]
    for name in ("SetForegroundWindow", "BringWindowToTop", "IsIconic"):
        getattr(user32, name).argtypes = [hwnd]
    user32.ShowWindow.argtypes = [hwnd, ctypes.c_int]
    if user32.IsIconic(handle):
        user32.ShowWindow(handle, _SW_RESTORE)
    foreground = user32.GetForegroundWindow()
    if foreground == handle:
        return True
    answers = _close_foreground_menu(user32, foreground) if foreground else False
    current = kernel32.GetCurrentThreadId()
    other = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    # Sharing input with a hung app would hang this one too
    attached = (answers and other not in {0, current}) and bool(
        user32.AttachThreadInput(current, other, True)  # noqa: FBT003 - Win32 BOOL
    )
    try:
        user32.BringWindowToTop(handle)
        user32.SetForegroundWindow(handle)
    finally:
        if attached:
            user32.AttachThreadInput(current, other, False)  # noqa: FBT003
    return int(user32.GetForegroundWindow() or 0) == handle


def let_pipe_server_take_foreground(
    pipe: int,
) -> bool:  # pragma: no cover - Windows desktop
    """Let the process serving ``pipe`` bring its window to the front.

    Windows only lets the process the user last acted on take the foreground,
    and flashes the taskbar button of any other that tries. A program started
    from Explorer has that right and may pass it on. The right lapses at the
    user's next input elsewhere, so a slow start can't interrupt them.

    Returns:
        Whether Windows accepted the handover.
    """
    if sys.platform != "win32":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetNamedPipeServerProcessId.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.POINTER(ctypes.wintypes.ULONG),
    ]
    user32.AllowSetForegroundWindow.argtypes = [ctypes.wintypes.DWORD]
    process = ctypes.wintypes.ULONG()
    return bool(
        kernel32.GetNamedPipeServerProcessId(pipe, ctypes.byref(process))
        and user32.AllowSetForegroundWindow(process.value)
    )
