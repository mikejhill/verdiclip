"""Waiting that touch journeys share."""

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from verdiclip.touch.contact import TOUCH_SETTLE_MS


def settle() -> None:
    """Outlast the pause between lifting a finger and what that does.

    A fixed wait can run out on a stalled machine before Qt delivers the timer
    that ends the pause, so this waits for a later timer instead.
    """
    passed: list[bool] = []
    QTimer.singleShot(TOUCH_SETTLE_MS + 40, lambda: passed.append(True))
    while not passed:
        QTest.qWait(10)
    QApplication.processEvents()
