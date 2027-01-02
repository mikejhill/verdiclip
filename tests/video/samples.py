"""Small videos to edit, and pretend speakers."""

from __future__ import annotations

import time
from array import array
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import av

from verdiclip.exceptions import PlatformError
from verdiclip.platform.sound import CHANNELS, FRAME_BYTES, SAMPLE_RATE
from verdiclip.recording.encoder import VideoEncoder
from verdiclip.settings import VideoFormat

RED, GREEN, BLUE = (200, 20, 20), (20, 200, 20), (20, 20, 200)
COLORS = (RED, GREEN, BLUE)
LEVELS = (1000, 4000, 9000)
SIZE = (160, 120)
RATE = 20


def make_video(path: Path, *, sound: bool = True, seconds: int = 1) -> Path:
    """Write red, green, then blue, each for ``seconds`` and each louder."""
    encoder = VideoEncoder(path, VideoFormat(path.suffix[1:]), SIZE, RATE, sound=sound)
    row = VideoEncoder.row_pixels(SIZE)
    each = RATE * seconds
    for index in range(3 * each):
        part = index // each
        red, green, blue = COLORS[part]
        pixels = bytes([blue, green, red, 0]) * (row * SIZE[1])
        encoder.write_picture(VideoEncoder.picture(SIZE, pixels), index / RATE)
        level = LEVELS[part]
        wave = ([level] * 50 * CHANNELS + [-level] * 50 * CHANNELS) * (
            SAMPLE_RATE // RATE // 100
        )
        encoder.write_sound(array("h", wave).tobytes())
    encoder.close()
    return path


def near(one: tuple[int, ...], other: tuple[int, ...], tolerance: int = 12) -> bool:
    """Return whether two colors look the same."""
    return all(abs(a - b) <= tolerance for a, b in zip(one, other, strict=True))


def color_of(frame: av.VideoFrame) -> tuple[int, int, int]:
    """Return the middle pixel."""
    rgb = frame.reformat(format="rgb24")
    plane = rgb.planes[0]
    at = rgb.height // 2 * plane.line_size + rgb.width // 2 * 3
    red, green, blue = bytes(plane)[at : at + 3]
    return red, green, blue


def colors_in(path: Path) -> list[tuple[int, int, int]]:
    """Return the color of each picture in ``path``."""
    with av.open(str(path)) as file:
        return [color_of(frame) for frame in file.decode(video=0)]


@dataclass(slots=True)
class FakeSpeaker:
    """Plays in real time into nothing, ``speed`` times as fast."""

    speed: float = 1.0
    heard: bytearray = field(default_factory=bytearray)
    started: float | None = None
    unplugged: bool = False
    closed: bool = False

    def _check(self) -> None:
        if self.unplugged:
            msg = "gone"
            raise OSError(msg)

    def room(self) -> int:
        """Return the room in a buffer of 0.4 s."""
        self._check()
        queued = len(self.heard) // FRAME_BYTES - self.played()
        return SAMPLE_RATE * 2 // 5 - queued

    def write(self, samples: bytes) -> None:
        """Keep ``samples``."""
        self._check()
        if samples and self.started is None:
            self.started = time.perf_counter()
        self.heard += samples

    def played(self) -> int:
        """Return what a real device would have played by now."""
        self._check()
        if self.started is None:
            return 0
        passed = (time.perf_counter() - self.started) * self.speed
        return min(len(self.heard) // FRAME_BYTES, int(passed * SAMPLE_RATE))

    def close(self) -> None:
        """Remember it."""
        self.closed = True


@dataclass(slots=True)
class FakeSpeakers:
    """Hands out speakers, unless ``missing``."""

    missing: bool = False
    speed: float = 1.0
    opened: list[FakeSpeaker] = field(default_factory=list)

    @contextmanager
    def on_this_thread(self) -> Generator[None]:
        """Need nothing."""
        yield

    def open_speaker(self) -> FakeSpeaker:
        """Return the next speaker."""
        if self.missing:
            msg = "There are no speakers"
            raise PlatformError(msg)
        self.opened.append(FakeSpeaker(self.speed))
        return self.opened[-1]
