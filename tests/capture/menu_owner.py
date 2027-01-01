"""Another app with a menu open: run as a script by test_menu_focus_native.py."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget

from verdiclip.platform.windows import bring_to_front

_TPM_RETURNCMD = 0x0100


def main() -> None:
    """Show a window, open a native menu on it, and stay until killed."""
    user32 = ctypes.WinDLL("user32")
    user32.CreatePopupMenu.restype = ctypes.wintypes.HMENU
    user32.AppendMenuW.argtypes = [
        ctypes.wintypes.HMENU,
        ctypes.wintypes.UINT,
        ctypes.c_size_t,
        ctypes.wintypes.LPCWSTR,
    ]
    user32.TrackPopupMenu.argtypes = [
        ctypes.wintypes.HMENU,
        ctypes.wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.wintypes.HWND,
        ctypes.c_void_p,
    ]
    app = QApplication(sys.argv)
    window = QWidget()
    window.setGeometry(100, 100, 500, 400)
    window.setWindowTitle(sys.argv[1])
    window.show()

    def open_menu() -> None:
        bring_to_front(int(window.winId()))
        menu = user32.CreatePopupMenu()
        for number in range(1, 9):
            user32.AppendMenuW(menu, 0, number, f"Item {number}")
        user32.TrackPopupMenu(
            menu, _TPM_RETURNCMD, 200, 200, 0, int(window.winId()), None
        )

    QTimer.singleShot(200, open_menu)
    QTimer.singleShot(30_000, app.quit)
    app.exec()


if __name__ == "__main__":
    main()
