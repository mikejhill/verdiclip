"""Recorded time, with pauses left out."""

from __future__ import annotations

from verdiclip.recording.clock import RecordingClock


class Hands:
    """A clock the test moves."""

    def __init__(self) -> None:
        self.at = 100.0

    def __call__(self) -> float:
        """Return the time."""
        return self.at


def test_nothing_is_recorded_before_the_start() -> None:
    """A new clock stands still and knows no moment."""
    clock = RecordingClock(Hands())

    assert clock.elapsed == 0
    assert not clock.running
    assert clock.at(100) is None
    clock.pause()  # Harmless
    assert not clock.running


def test_pauses_do_not_count() -> None:
    """Time resumes where it stopped; moments in a pause have no time."""
    hands = Hands()
    clock = RecordingClock(hands)
    clock.start()
    hands.at = 103
    assert clock.elapsed == 3
    clock.pause()
    clock.pause()
    hands.at = 110
    assert clock.elapsed == 3
    clock.start()
    clock.start()
    hands.at = 112

    assert clock.running
    assert clock.elapsed == 5
    assert clock.at(99) is None
    assert clock.at(101) == 1
    assert clock.at(105) is None
    assert clock.at(111) == 4
