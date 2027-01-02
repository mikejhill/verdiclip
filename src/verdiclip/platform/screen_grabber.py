"""Copy an area of the screen many times a second, pointer included (GDI)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
from collections.abc import Callable
from typing import Any, Final

from verdiclip.exceptions import PlatformError
from verdiclip.geometry import Rect

logger = logging.getLogger(__name__)

_SRCCOPY: Final = 0x00CC0020
_DIB_RGB_COLORS: Final = 0
_CURSOR_SHOWING: Final = 1
_DI_NORMAL: Final = 3
_SM_CXCURSOR: Final = 13
_MONITOR_DEFAULTTONEAREST: Final = 2
_MDT_EFFECTIVE_DPI: Final = 0
_DEFAULT_DPI: Final = 96


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = (
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    )


class _CursorInfo(ctypes.Structure):
    _fields_ = (
        ("cbSize", wt.DWORD),
        ("flags", wt.DWORD),
        ("hCursor", wt.HANDLE),
        ("ptScreenPos", wt.POINT),
    )


class _IconInfo(ctypes.Structure):
    _fields_ = (
        ("fIcon", wt.BOOL),
        ("xHotspot", wt.DWORD),
        ("yHotspot", wt.DWORD),
        ("hbmMask", wt.HBITMAP),
        ("hbmColor", wt.HBITMAP),
    )


class _Bitmap(ctypes.Structure):
    _fields_ = (
        ("bmType", wt.LONG),
        ("bmWidth", wt.LONG),
        ("bmHeight", wt.LONG),
        ("bmWidthBytes", wt.LONG),
        ("bmPlanes", wt.WORD),
        ("bmBitsPixel", wt.WORD),
        ("bmBits", ctypes.c_void_p),
    )


# The result, then the arguments
_SIGNATURES: Final[dict[str, tuple[Any, ...]]] = {
    "GetDC": (wt.HDC, wt.HWND),
    "ReleaseDC": (ctypes.c_int, wt.HWND, wt.HDC),
    "GetCursorInfo": (wt.BOOL, ctypes.POINTER(_CursorInfo)),
    "GetIconInfo": (wt.BOOL, wt.HANDLE, ctypes.POINTER(_IconInfo)),
    "DrawIconEx": (
        wt.BOOL,
        wt.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wt.HANDLE,
        ctypes.c_int,
        ctypes.c_int,
        wt.UINT,
        wt.HBRUSH,
        wt.UINT,
    ),
    "MonitorFromPoint": (wt.HMONITOR, wt.POINT, wt.DWORD),
    "GetSystemMetricsForDpi": (ctypes.c_int, ctypes.c_int, wt.UINT),
    "CreateCompatibleDC": (wt.HDC, wt.HDC),
    "CreateDIBSection": (
        wt.HBITMAP,
        wt.HDC,
        ctypes.POINTER(_BitmapInfoHeader),
        wt.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wt.HANDLE,
        wt.DWORD,
    ),
    "SelectObject": (wt.HGDIOBJ, wt.HDC, wt.HGDIOBJ),
    "GetObjectW": (ctypes.c_int, wt.HANDLE, ctypes.c_int, ctypes.c_void_p),
    "DeleteObject": (wt.BOOL, wt.HGDIOBJ),
    "DeleteDC": (wt.BOOL, wt.HDC),
    "BitBlt": (
        wt.BOOL,
        wt.HDC,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wt.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wt.DWORD,
    ),
    "GdiFlush": (wt.BOOL,),
    "GetDpiForMonitor": (
        ctypes.c_long,
        wt.HMONITOR,
        ctypes.c_int,
        ctypes.POINTER(wt.UINT),
        ctypes.POINTER(wt.UINT),
    ),
}


class Gdi:
    """The Windows functions a grabber needs, by name."""

    def __init__(self) -> None:
        libraries = [
            ctypes.WinDLL(name, use_last_error=True)
            for name in ("user32", "gdi32", "shcore")
        ]
        self._functions: dict[str, Callable[..., Any]] = {}
        for name, (result, *arguments) in _SIGNATURES.items():
            library = next(each for each in libraries if hasattr(each, name))
            function = library[name]
            function.restype = result
            function.argtypes = arguments
            self._functions[name] = function

    def __call__(self, name: str, *arguments: object) -> Any:  # noqa: ANN401 - Win32
        """Call Windows function ``name``."""
        return self._functions[name](*arguments)


class GdiScreenGrabber:
    """Copies ``area`` into one reused bitmap. Use and close on one thread.

    Plain ``SRCCOPY`` includes see-through windows, because Windows composes
    the desktop before GDI reads it. Adding ``CAPTUREBLT`` would only make the
    real pointer flicker.
    """

    def __init__(
        self,
        area: Rect,
        row_pixels: int,
        *,
        show_pointer: bool,
        gdi: Callable[..., Any] | None = None,
    ) -> None:
        """Allocate the bitmap, with rows ``row_pixels`` long.

        Raises:
            PlatformError: If Windows has no room for it.
        """
        self._gdi = gdi if gdi is not None else Gdi()
        self._left, self._top = int(area.x), int(area.y)
        self._width, self._height = int(area.width), int(area.height)
        self._show_pointer = show_pointer
        header = _BitmapInfoHeader(
            biSize=ctypes.sizeof(_BitmapInfoHeader),
            biWidth=row_pixels,
            biHeight=-self._height,  # Top row first
            biPlanes=1,
            biBitCount=32,
        )
        bits = ctypes.c_void_p()
        self._memory = self._gdi("CreateCompatibleDC", None)
        self._bitmap = self._gdi(
            "CreateDIBSection",
            self._memory,
            ctypes.byref(header),
            _DIB_RGB_COLORS,
            ctypes.byref(bits),
            None,
            0,
        )
        if not self._bitmap or bits.value is None:
            self._gdi("DeleteDC", self._memory)
            msg = "Windows has no memory for recording this area"
            raise PlatformError(msg)
        self._previous = self._gdi("SelectObject", self._memory, self._bitmap)
        size = row_pixels * self._height * 4
        self._pixels = (ctypes.c_ubyte * size).from_address(bits.value)

    def grab(self) -> ctypes.Array[ctypes.c_ubyte] | None:
        """Copy the screen now; the result is overwritten by the next call.

        None while Windows shows nobody the desktop: it is locked, or asks for
        an administrator's permission.
        """
        # A fresh one each time: it goes stale when monitors change
        screen = self._gdi("GetDC", None)
        if not screen:
            return None
        try:
            copied = self._gdi(
                "BitBlt",
                self._memory,
                0,
                0,
                self._width,
                self._height,
                screen,
                self._left,
                self._top,
                _SRCCOPY,
            )
        finally:
            self._gdi("ReleaseDC", None, screen)
        if not copied:
            return None
        if self._show_pointer:
            self._draw_pointer()
        self._gdi("GdiFlush")  # Drawing may still be queued
        return self._pixels

    def _draw_pointer(self) -> None:
        """Draw the pointer where it is, as large as its monitor shows it."""
        info = _CursorInfo(cbSize=ctypes.sizeof(_CursorInfo))
        if not self._gdi("GetCursorInfo", ctypes.byref(info)):
            return
        if info.flags != _CURSOR_SHOWING or not info.hCursor:
            return
        icon = _IconInfo()
        if not self._gdi("GetIconInfo", info.hCursor, ctypes.byref(icon)):
            return
        try:
            drawn = _Bitmap()
            self._gdi(
                "GetObjectW",
                icon.hbmColor or icon.hbmMask,
                ctypes.sizeof(drawn),
                ctypes.byref(drawn),
            )
        finally:
            for bitmap in (icon.hbmColor, icon.hbmMask):
                if bitmap:
                    self._gdi("DeleteObject", bitmap)
        if drawn.bmWidth <= 0:
            return
        shown = max(drawn.bmWidth, self._pointer_size(info.ptScreenPos))
        scale = shown / drawn.bmWidth
        # A black and white pointer's bitmap stacks two masks
        height = drawn.bmHeight if icon.hbmColor else drawn.bmHeight // 2
        self._gdi(
            "DrawIconEx",
            self._memory,
            info.ptScreenPos.x - self._left - round(icon.xHotspot * scale),
            info.ptScreenPos.y - self._top - round(icon.yHotspot * scale),
            info.hCursor,
            shown,
            round(height * scale),
            0,
            None,
            _DI_NORMAL,
        )

    def _pointer_size(self, at: wt.POINT) -> int:
        """Return how wide Windows shows a pointer on the monitor at ``at``."""
        across, down = wt.UINT(_DEFAULT_DPI), wt.UINT(_DEFAULT_DPI)
        monitor = self._gdi("MonitorFromPoint", at, _MONITOR_DEFAULTTONEAREST)
        self._gdi(
            "GetDpiForMonitor",
            monitor,
            _MDT_EFFECTIVE_DPI,
            ctypes.byref(across),
            ctypes.byref(down),
        )
        return int(self._gdi("GetSystemMetricsForDpi", _SM_CXCURSOR, across.value))

    def close(self) -> None:
        """Free the bitmap; ``grab``'s result must not be read after this."""
        self._gdi("SelectObject", self._memory, self._previous)
        self._gdi("DeleteObject", self._bitmap)
        self._gdi("DeleteDC", self._memory)
