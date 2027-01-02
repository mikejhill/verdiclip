"""The wait before a delayed capture, on a clock the test moves."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from pytestqt.qtbot import QtBot

from verdiclip.capture.countdown import CLEAR_MS, CaptureCountdown, CountdownBadge


@dataclass
class Clock:
    """Seconds that pass only when told to."""

    now: float = 100.0

    def __call__(self) -> float:
        """Return the time."""
        return self.now


class Rig:
    """A countdown, its clock, and what it reported."""

    def __init__(self) -> None:
        self.clock = Clock()
        self.countdown = CaptureCountdown(clock=self.clock)
        self.finished = 0
        self.states: list[bool] = []
        self.countdown.finished.connect(self._on_finished)
        self.countdown.active_changed.connect(self.states.append)

    def _on_finished(self) -> None:
        self.finished += 1

    def sleep(self) -> float:
        """Let the running timer elapse; return the seconds it waited."""
        timer = self.countdown._timer
        assert timer.isActive()
        waited = timer.interval() / 1000
        self.clock.now += waited
        timer.timeout.emit()
        return waited

    @property
    def text(self) -> str:
        """Return what the badge says."""
        badge = self.countdown.badge
        assert badge is not None
        assert badge.isVisible()
        return badge.text()


@pytest.fixture
def rig(qtbot: QtBot) -> Iterator[Rig]:
    """Return a fresh countdown."""
    del qtbot
    created = Rig()
    yield created
    created.countdown.cancel()


def test_counts_each_second_then_clears_the_screen_first(rig: Rig) -> None:
    """UX-CAP-23: 3, 2, 1, no badge, capture, after exactly three seconds."""
    rig.countdown.start(3)
    texts = [rig.text]
    waits = [rig.sleep()]
    texts.append(rig.text)
    waits.append(rig.sleep())
    texts.append(rig.text)
    waits.append(rig.sleep())

    assert [text.split("·")[0].strip() for text in texts] == [
        "Capturing in 3",
        "Capturing in 2",
        "Capturing in 1",
    ]
    assert rig.countdown.badge is None  # Gone before the screen freezes
    assert rig.countdown.active
    assert rig.finished == 0
    waits.append(rig.sleep())
    assert waits == pytest.approx([1, 1, 1 - CLEAR_MS / 1000, CLEAR_MS / 1000])
    assert rig.finished == 1
    assert not rig.countdown.active
    assert rig.states == [True, False]


def test_waking_late_catches_up(rig: Rig) -> None:
    """A stalled event loop skips seconds instead of stretching the wait."""
    rig.countdown.start(5)
    rig.clock.now += 3.5
    rig.countdown._timer.timeout.emit()
    assert rig.text.startswith("Capturing in 2 ")
    rig.clock.now += 9
    rig.countdown._timer.timeout.emit()
    assert rig.finished == 1


def test_clicking_the_badge_cancels(rig: Rig) -> None:
    """UX-CAP-23: a click ends the wait without a capture."""
    rig.countdown.start(3)
    badge = rig.countdown.badge
    assert badge is not None
    QTest.mouseClick(badge, Qt.MouseButton.LeftButton)
    assert not badge.isVisible()
    assert not rig.countdown._timer.isActive()
    assert rig.states == [True, False]
    assert rig.finished == 0


def test_starting_again_starts_over(rig: Rig) -> None:
    """A second start replaces the first countdown and its badge."""
    rig.countdown.start(3)
    first = rig.countdown.badge
    assert first is not None
    rig.countdown.start(10)
    assert not first.isVisible()
    assert rig.text.startswith("Capturing in 10 ")
    assert rig.states == [True]


def test_badge_stays_out_of_the_way(qtbot: QtBot) -> None:
    """UX-CAP-23: top center, never focused, one size, asked out of captures."""
    handles: list[int] = []

    def exclude(handle: int) -> bool:
        handles.append(handle)
        return True

    badge = CountdownBadge(10, exclude=exclude)
    qtbot.addWidget(badge)
    badge.show_at_top(QPoint(-9999, -9999))  # Off every monitor: the primary one
    area = QGuiApplication.primaryScreen().availableGeometry()
    size = badge.size()
    badge.set_seconds(1)

    assert handles == [int(badge.winId())]
    assert abs(badge.geometry().center().x() - area.center().x()) <= 1
    assert area.top() <= badge.y() < area.top() + 50
    assert badge.size() == size
    assert badge.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert badge.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
