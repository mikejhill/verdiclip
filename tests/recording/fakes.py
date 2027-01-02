"""A pretend screen, speakers, and microphone to record from."""

from __future__ import annotations

import math
import time
from array import array
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import av

from verdiclip.exceptions import PlatformError
from verdiclip.geometry import Rect
from verdiclip.platform.sound import CHANNELS, SAMPLE_RATE, HeardSound
from verdiclip.recording.models import SoundSource

TEAL = (20, 140, 120)


@dataclass(slots=True)
class FakeScreen:
    """One color, unless locked."""

    pixels: bytes
    devices: FakeDevices
    closed: bool = False

    def grab(self) -> bytes | None:
        """Return the picture, or None while locked."""
        if self.devices.broken_screen:
            msg = "monitor on fire"
            raise RuntimeError(msg)
        return None if self.devices.locked else self.pixels

    def close(self) -> None:
        """Remember it."""
        self.closed = True


@dataclass(slots=True)
class FakeSound:
    """A steady level, heard in real time."""

    level: int
    heard_until: float = field(default_factory=time.perf_counter)
    closed: bool = False

    def read(self) -> list[HeardSound]:
        """Return the sound since the last call."""
        now = time.perf_counter()
        count = int((now - self.heard_until) * SAMPLE_RATE)
        packet = HeardSound(
            self.heard_until, array("h", [self.level] * count * CHANNELS).tobytes()
        )
        self.heard_until += count / SAMPLE_RATE
        return [packet]

    def close(self) -> None:
        """Remember it."""
        self.closed = True


@dataclass(slots=True)
class FakeDevices:
    """Everything a recording can use; set fields to make things go wrong."""

    color: tuple[int, int, int] = TEAL
    locked: bool = False
    broken_screen: bool = False
    missing: dict[SoundSource, str] = field(default_factory=dict)
    screens: list[FakeScreen] = field(default_factory=list)
    areas: list[Rect] = field(default_factory=list)
    sounds: dict[SoundSource, FakeSound] = field(default_factory=dict)

    @contextmanager
    def on_this_thread(self) -> Generator[None]:
        """Need nothing."""
        yield

    def open_screen(
        self, area: Rect, row_pixels: int, *, show_pointer: bool
    ) -> FakeScreen:
        """Return a screen filled with ``color``."""
        del show_pointer
        red, green, blue = self.color
        pixels = bytes([blue, green, red, 0]) * (row_pixels * int(area.height))
        self.areas.append(area)
        self.screens.append(FakeScreen(pixels, self))
        return self.screens[-1]

    def open_sound(self, source: SoundSource) -> FakeSound:
        """Return a device, unless it is ``missing``."""
        if source in self.missing:
            raise PlatformError(self.missing[source])
        self.sounds[source] = FakeSound(3000 if source is SoundSource.SYSTEM else 5000)
        return self.sounds[source]


@dataclass(frozen=True, slots=True)
class Video:
    """What a player would find in a file."""

    size: tuple[int, int]
    times: list[float]
    color: tuple[int, int, int]  # Of the middle pixel of the middle picture
    sound_seconds: float
    loudness: float  # Of half a second in the middle; 0 is silence
    codecs: tuple[str, ...]

    @classmethod
    def read(cls, path: Path) -> Video:
        """Decode all of ``path``."""
        with av.open(str(path)) as file:
            pictures = list(file.decode(video=0))
            codecs = tuple(
                s.codec_context.name for s in (*file.streams.video, *file.streams.audio)
            )
            has_sound = bool(file.streams.audio)
        middle = pictures[len(pictures) // 2].reformat(format="rgb24")
        plane = middle.planes[0]
        at = middle.height // 2 * plane.line_size + middle.width // 2 * 3
        red, green, blue = bytes(plane)[at : at + 3]
        samples = array("h")
        if has_sound:
            to_16_bit = av.AudioResampler("s16", "stereo", SAMPLE_RATE)
            with av.open(str(path)) as file:
                for frame in file.decode(audio=0):
                    for part in to_16_bit.resample(frame):
                        size = part.samples * CHANNELS * 2
                        samples.frombytes(bytes(part.planes[0])[:size])
        return cls(
            size=(middle.width, middle.height),
            times=[p.time or 0.0 for p in pictures],
            color=(red, green, blue),
            sound_seconds=len(samples) / CHANNELS / SAMPLE_RATE,
            loudness=_loudness(samples),
            codecs=codecs,
        )

    def looks(self, color: tuple[int, int, int], tolerance: int = 6) -> bool:
        """Return whether the picture has ``color``, give or take compression."""
        return all(
            abs(a - b) <= tolerance for a, b in zip(self.color, color, strict=True)
        )


def _loudness(samples: array[int]) -> float:
    middle, reach = len(samples) // 2, SAMPLE_RATE // 2
    heard = samples[max(0, middle - reach) : middle + reach]
    return math.sqrt(sum(s * s for s in heard) / len(heard)) if heard else 0.0
