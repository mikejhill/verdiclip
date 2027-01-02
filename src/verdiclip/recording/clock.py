"""Turn the time on the wall into the time in the recording."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(slots=True)
class _Stretch:
    """An unpaused stretch of recording, in clock seconds."""

    begin: float
    offset: float  # Recorded seconds before it
    end: float | None = None


class RecordingClock:
    """Count recorded seconds, leaving out pauses. Safe to use from any thread."""

    def __init__(self, now: Callable[[], float] = time.perf_counter) -> None:
        self._now = now
        self._lock = threading.Lock()
        self._stretches: list[_Stretch] = []

    def start(self) -> None:
        """Start, or go on after a pause."""
        with self._lock:
            last = self._stretches[-1] if self._stretches else None
            if last is not None and last.end is None:
                return
            offset = (
                0.0 if last is None else last.offset + (last.end or 0.0) - last.begin
            )
            self._stretches.append(_Stretch(self._now(), offset))

    def pause(self) -> None:
        """Stop counting until the next ``start``."""
        with self._lock:
            if self._stretches and self._stretches[-1].end is None:
                self._stretches[-1].end = self._now()

    @property
    def running(self) -> bool:
        """Return whether time is being counted now."""
        with self._lock:
            return bool(self._stretches) and self._stretches[-1].end is None

    @property
    def elapsed(self) -> float:
        """Return the seconds recorded so far."""
        with self._lock:
            if not self._stretches:
                return 0.0
            last = self._stretches[-1]
            end = self._now() if last.end is None else last.end
            return last.offset + end - last.begin

    def at(self, moment: float) -> float | None:
        """Return the recorded time of clock reading ``moment``.

        None if nothing was being recorded then.
        """
        with self._lock:
            for stretch in reversed(self._stretches):
                if moment >= stretch.begin:
                    if stretch.end is not None and moment > stretch.end:
                        return None
                    return stretch.offset + moment - stretch.begin
        return None
