"""Let a window draw its own title bar while Windows keeps running its frame.

The window stays an ordinary framed one, so snapping, shadow, rounded corners,
animations, and the system menu are all Windows' own. Only the strip that held
the title is handed to the window's contents, which say what each spot in it is.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
from enum import IntEnum
from typing import Final, Protocol

from PySide6.QtGui import QGuiApplication

WM_NCCALCSIZE: Final = 0x0083
WM_NCHITTEST: Final = 0x0084
WM_NCMOUSEMOVE: Final = 0x00A0
WM_NCLBUTTONDOWN: Final = 0x00A1
WM_NCLBUTTONUP: Final = 0x00A2
WM_NCLBUTTONDBLCLK: Final = 0x00A3
WM_NCRBUTTONUP: Final = 0x00A5
WM_NCMOUSELEAVE: Final = 0x02A2
_POINTER_MESSAGES: Final = frozenset(
    {
        WM_NCMOUSEMOVE,
        WM_NCLBUTTONDOWN,
        WM_NCLBUTTONUP,
        WM_NCLBUTTONDBLCLK,
        WM_NCMOUSELEAVE,
    }
)
_SWP_FRAME_ONLY: Final = 0x0020 | 0x0002 | 0x0004 | 0x0010  # Changed; no move, z, focus


class FrameArea(IntEnum):
    """What a spot in the title bar is to Windows; values are its hit codes."""

    CONTENT = 1
    DRAG = 2
    MENU = 3
    MAXIMIZE = 9
    TOP = 12
    TOP_LEFT = 13


_MENU_AREAS: Final = frozenset({FrameArea.DRAG, FrameArea.MENU})


class TitleHost(Protocol):
    """The window whose title bar this is."""

    def frame_area(self, x: float, y: float) -> FrameArea:
        """Return what is at a spot, in physical pixels from the contents' corner."""

    def show_maximize_state(self, *, hovered: bool, pressed: bool) -> None:
        """Light the maximize button."""

    def toggle_maximized(self) -> None:
        """Maximize or restore the window."""


class FrameApi(Protocol):
    """The native calls, injectable for deterministic tests."""

    def default(self, message: ctypes.wintypes.MSG) -> int:
        """Let Windows handle ``message`` as if the window were ordinary."""

    def is_maximized(self, handle: int) -> bool:
        """Return whether the window fills its monitor."""

    def top_overhang(self, handle: int) -> int:
        """Return how far a maximized window reaches past its monitor's top."""

    def hidden_taskbar(self, handle: int) -> tuple[int, int, int, int]:
        """Return the pixels to leave at each edge for a taskbar that hides."""

    def to_client(self, handle: int, parameter: int) -> tuple[int, int]:
        """Map a message's screen position to the window's contents."""

    def watch_leave(self, handle: int) -> None:
        """Ask for one message when the pointer leaves the frame."""

    def show_menu(self, handle: int, parameter: int) -> None:
        """Open the system menu at a message's screen position."""

    def strip_caption(self, handle: int) -> None:
        """Have Windows measure the frame again, keeping the contents' size."""


class _MonitorInfo(ctypes.Structure):
    _fields_ = (
        ("size", ctypes.wintypes.DWORD),
        ("monitor", ctypes.wintypes.RECT),
        ("work", ctypes.wintypes.RECT),
        ("flags", ctypes.wintypes.DWORD),
    )


class _AppBarData(ctypes.Structure):
    _fields_ = (
        ("size", ctypes.wintypes.DWORD),
        ("window", ctypes.wintypes.HWND),
        ("callback", ctypes.wintypes.UINT),
        ("edge", ctypes.wintypes.UINT),
        ("area", ctypes.wintypes.RECT),
        ("parameter", ctypes.wintypes.LPARAM),
    )


class _TrackMouse(ctypes.Structure):
    _fields_ = (
        ("size", ctypes.wintypes.DWORD),
        ("flags", ctypes.wintypes.DWORD),
        ("window", ctypes.wintypes.HWND),
        ("hover", ctypes.wintypes.DWORD),
    )


class Win32FrameApi:  # pragma: no cover - needs real Windows frames
    """Calls into user32 and shell32."""

    _SIZE_FRAME: Final = 33  # SM_CYSIZEFRAME
    _PADDING: Final = 92  # SM_CXPADDEDBORDER
    _GET_HIDING_BAR: Final = 11  # ABM_GETAUTOHIDEBAREX
    _HIDING_BAR_ROOM: Final = 2
    _LEAVE_FRAME: Final = 0x0002 | 0x0010  # TME_LEAVE | TME_NONCLIENT
    # Undocumented, but what the taskbar sends, and unchanged since Windows 95
    _SHOW_MENU: Final = 0x0313

    def __init__(self) -> None:
        # Private library objects, so these signatures stay out of others' way
        user32 = ctypes.WinDLL("user32")
        shell32 = ctypes.WinDLL("shell32")
        handle, types = ctypes.wintypes.HWND, ctypes.wintypes
        user32.DefWindowProcW.argtypes = (
            handle,
            types.UINT,
            types.WPARAM,
            types.LPARAM,
        )
        user32.DefWindowProcW.restype = types.LPARAM
        user32.IsZoomed.argtypes = (handle,)
        user32.GetDpiForWindow.argtypes = (handle,)
        user32.GetSystemMetricsForDpi.argtypes = (ctypes.c_int, types.UINT)
        user32.MonitorFromWindow.argtypes = (handle, types.DWORD)
        user32.MonitorFromWindow.restype = types.HMONITOR
        user32.GetMonitorInfoW.argtypes = (types.HMONITOR, ctypes.c_void_p)
        user32.ScreenToClient.argtypes = (handle, ctypes.c_void_p)
        user32.ClientToScreen.argtypes = (handle, ctypes.c_void_p)
        user32.GetWindowRect.argtypes = (handle, ctypes.c_void_p)
        user32.PostMessageW.argtypes = (
            handle,
            types.UINT,
            types.WPARAM,
            types.LPARAM,
        )
        user32.TrackMouseEvent.argtypes = (ctypes.c_void_p,)
        user32.SetWindowPos.argtypes = (
            handle,
            handle,
            *(ctypes.c_int,) * 4,
            types.UINT,
        )
        shell32.SHAppBarMessage.argtypes = (types.DWORD, ctypes.c_void_p)
        shell32.SHAppBarMessage.restype = ctypes.c_size_t
        self._user32, self._shell32 = user32, shell32

    def default(self, message: ctypes.wintypes.MSG) -> int:
        """Return DefWindowProc's answer."""
        return int(
            self._user32.DefWindowProcW(
                message.hWnd, message.message, message.wParam, message.lParam
            )
        )

    def is_maximized(self, handle: int) -> bool:
        """Return the native maximized flag."""
        return bool(self._user32.IsZoomed(handle))

    def top_overhang(self, handle: int) -> int:
        """Return the thickness of the sizing border at the window's scale."""
        dpi = self._user32.GetDpiForWindow(handle)
        metric = self._user32.GetSystemMetricsForDpi
        return int(metric(self._SIZE_FRAME, dpi) + metric(self._PADDING, dpi))

    def hidden_taskbar(self, handle: int) -> tuple[int, int, int, int]:
        """Look for a hiding taskbar on each edge of the window's monitor."""
        monitor = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo))
        nearest = self._user32.MonitorFromWindow(handle, 2)
        if not self._user32.GetMonitorInfoW(nearest, ctypes.byref(monitor)):
            return 0, 0, 0, 0

        def room(edge: int) -> int:
            data = _AppBarData(
                size=ctypes.sizeof(_AppBarData), edge=edge, area=monitor.monitor
            )
            bar = self._shell32.SHAppBarMessage(
                self._GET_HIDING_BAR, ctypes.byref(data)
            )
            return self._HIDING_BAR_ROOM if bar else 0

        return room(0), room(1), room(2), room(3)

    def to_client(self, handle: int, parameter: int) -> tuple[int, int]:
        """Unpack two signed coordinates and map them."""
        point = ctypes.wintypes.POINT(
            ctypes.c_short(parameter & 0xFFFF).value,
            ctypes.c_short((parameter >> 16) & 0xFFFF).value,
        )
        self._user32.ScreenToClient(handle, ctypes.byref(point))
        return int(point.x), int(point.y)

    def watch_leave(self, handle: int) -> None:
        """Request WM_NCMOUSELEAVE."""
        track = _TrackMouse(
            size=ctypes.sizeof(_TrackMouse), flags=self._LEAVE_FRAME, window=handle
        )
        self._user32.TrackMouseEvent(ctypes.byref(track))

    def show_menu(self, handle: int, parameter: int) -> None:
        """Ask as the taskbar does, so Windows picks which commands apply."""
        self._user32.PostMessageW(handle, self._SHOW_MENU, 0, parameter)

    def strip_caption(self, handle: int) -> None:
        """Shorten the window by the title strip its contents gain."""
        corner = ctypes.wintypes.POINT(0, 0)
        frame = ctypes.wintypes.RECT()
        self._user32.ClientToScreen(handle, ctypes.byref(corner))
        self._user32.GetWindowRect(handle, ctypes.byref(frame))
        caption = 0 if self.is_maximized(handle) else corner.y - frame.top
        self._user32.SetWindowPos(
            handle,
            None,
            0,
            0,
            frame.right - frame.left,
            frame.bottom - frame.top - caption,
            _SWP_FRAME_ONLY,
        )


class TitleFrame:
    """Answer the messages that decide where a window's title bar is."""

    def __init__(self, host: TitleHost, api: FrameApi) -> None:
        self._host = host
        self._api = api
        self._pressed = False
        self._adopted = 0

    def adopt(self, handle: int) -> None:
        """Take over the title strip of a window Windows has just created."""
        self._adopted = handle
        self._api.strip_caption(handle)

    def handle(self, message: ctypes.wintypes.MSG) -> int | None:
        """Return the answer to ``message``, or None to leave it to Qt."""
        kind = message.message
        if kind == WM_NCCALCSIZE and message.wParam:
            # Qt has a window measured while still creating it. Without its caption
            # then, Qt would take the taller contents for the size asked for.
            if message.hWnd != self._adopted:
                return None
            return self._measure(message)
        if kind == WM_NCHITTEST:
            return self._hit(message)
        if kind == WM_NCRBUTTONUP and message.wParam in _MENU_AREAS:
            # Windows opens it only over a caption of its own
            self._api.show_menu(int(message.hWnd or 0), message.lParam)
            return 0
        if kind in _POINTER_MESSAGES:
            return self._point(message)
        return None

    def _measure(self, message: ctypes.wintypes.MSG) -> int:
        """Give the contents everything Windows would, and the title strip too."""
        area = ctypes.wintypes.RECT.from_address(message.lParam)
        top = area.top
        answer = self._api.default(message)
        area.top = top
        handle = int(message.hWnd or 0)
        if self._api.is_maximized(handle):
            left, above, right, below = self._api.hidden_taskbar(handle)
            area.top += self._api.top_overhang(handle) + above
            # A window over every pixel would keep a hidden taskbar from coming back
            area.left += left
            area.right -= right
            area.bottom -= below
        return answer

    def _hit(self, message: ctypes.wintypes.MSG) -> int:
        """Keep Windows' own borders, and ask the host about the rest."""
        answer = self._api.default(message)
        if answer != FrameArea.CONTENT:
            return answer
        spot = self._api.to_client(int(message.hWnd or 0), message.lParam)
        return int(self._host.frame_area(*spot))

    def _point(self, message: ctypes.wintypes.MSG) -> int | None:
        """Work the maximize button.

        Windows shows its snap layouts only over a maximize button it knows
        about, and then it keeps the pointer's messages from Qt.
        """
        over = (
            message.message != WM_NCMOUSELEAVE and message.wParam == FrameArea.MAXIMIZE
        )
        clicked = over and self._pressed and message.message == WM_NCLBUTTONUP
        if message.message in {WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK}:
            self._pressed = over
        elif message.message == WM_NCLBUTTONUP or not over:
            self._pressed = False
        self._host.show_maximize_state(hovered=over, pressed=self._pressed)
        if not over:
            return None
        if message.message == WM_NCMOUSEMOVE:
            self._api.watch_leave(int(message.hWnd or 0))
            return None
        if clicked:
            self._host.toggle_maximized()
        return 0  # Or Windows would draw and track its own button


def title_frame(host: TitleHost) -> TitleFrame | None:
    """Return a frame for ``host``, or None where there are no Windows frames."""
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return None
    return TitleFrame(host, Win32FrameApi())
