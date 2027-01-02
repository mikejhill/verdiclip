"""What to record, and what came of it."""

from __future__ import annotations

from collections.abc import Buffer
from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from verdiclip.geometry import Rect
from verdiclip.platform.sound import HeardSound
from verdiclip.settings import VideoFormat


class SoundSource(StrEnum):
    """A device whose sound can be recorded."""

    SYSTEM = "system"  # What the speakers play
    MICROPHONE = "microphone"


@dataclass(frozen=True, slots=True)
class RecordingPlan:
    """One recording to make; ``area`` is in physical desktop pixels."""

    area: Rect
    path: Path
    video_format: VideoFormat = VideoFormat.MP4
    frames_per_second: int = 30
    sounds: tuple[SoundSource, ...] = ()
    show_pointer: bool = True


@dataclass(frozen=True, slots=True)
class RecordingResult:
    """A finished video file; ``warning`` says what is wrong with it, if anything."""

    path: Path
    seconds: float
    warning: str = ""


class ScreenGrabber(Protocol):
    """Copies one area of the screen, over and over."""

    def grab(self) -> Buffer | None:
        """Return the pixels as 32-bit BGRX rows; None if Windows shows none now."""

    def close(self) -> None:
        """Release the screen."""


class SoundStream(Protocol):
    """Listens to one device."""

    def read(self) -> list[HeardSound]:
        """Return what was heard since the last call, without waiting."""

    def close(self) -> None:
        """Stop listening."""


class RecordingDevices(Protocol):
    """Opens what a recording takes its picture and sound from."""

    def on_this_thread(self) -> AbstractContextManager[object]:
        """Prepare the calling thread to open and use devices."""

    def open_screen(
        self, area: Rect, row_pixels: int, *, show_pointer: bool
    ) -> ScreenGrabber:
        """Return a grabber whose rows are ``row_pixels`` long.

        Raises:
            AppError: If the screen can't be read.
        """

    def open_sound(self, source: SoundSource) -> SoundStream:
        """Start listening to ``source``.

        Raises:
            AppError: If there is no such device, or Windows denies it.
        """
