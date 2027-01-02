"""Read pictures and sound from a video file, at any moment."""

from __future__ import annotations

from collections.abc import Generator, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Self

import av
from av.audio.resampler import AudioResampler
from av.container import InputContainer
from av.filter import Graph
from av.video.stream import VideoStream

from verdiclip.exceptions import VideoError
from verdiclip.platform.sound import FRAME_BYTES, SAMPLE_RATE
from verdiclip.video.edits import Span

_MICROSECONDS: Final = 1_000_000
# Decoding on is faster than seeking back to the last complete picture
_NEAR: Final = 1.0
# Seconds to seek further back if the file's index points too late
_STEPS_BACK: Final = (0.0, 2.0, 10.0)
# Seek early: a sound decoder's first samples after a jump are not right yet
_SOUND_LEAD_IN: Final = 0.2
# Closer than this is timestamp rounding; further apart is a gap in the sound
_TOLERANCE: Final = SAMPLE_RATE // 25
_DEFAULT_RATE: Final = 30.0
_FASTEST: Final = 240.0


@contextmanager
def video_errors(doing: str) -> Generator[None]:
    """Turn FFmpeg and file errors into ``VideoError``."""
    try:
        yield
    except (av.FFmpegError, OSError, ValueError) as err:
        reason = getattr(err, "strerror", None) or str(err)
        msg = f"Could not {doing}: {reason}"
        raise VideoError(msg) from err


@dataclass(frozen=True, slots=True)
class VideoInfo:
    """What a video file holds; the size is as shown, after any rotation."""

    size: tuple[int, int]
    duration: float
    frames_per_second: float
    has_sound: bool

    @classmethod
    def read(cls, path: Path) -> Self:
        """Look into ``path``.

        Raises:
            VideoError: If it isn't a video that can be played.
        """
        with video_errors(f"open {path.name}"), _opened(path) as file:
            if not file.streams.video:
                msg = f"{path.name} has no video"
                raise VideoError(msg)
            stream = file.streams.video[0]
            first = next(iter(file.decode(stream)), None)
            if first is None:
                msg = f"{path.name} has no pictures"
                raise VideoError(msg)
            width, height = first.width, first.height
            if first.rotation % 180:
                width, height = height, width
            return cls(
                size=(width, height),
                duration=_duration(file, path),
                frames_per_second=_rate(stream),
                has_sound=bool(file.streams.audio),
            )


def _opened(path: Path) -> InputContainer:
    file = av.open(str(path))
    assert isinstance(file, InputContainer)  # noqa: S101 - narrows the type
    return file


def _rate(stream: VideoStream) -> float:
    rate = float(stream.average_rate or 0)
    return rate if 1 <= rate <= _FASTEST else _DEFAULT_RATE


def _start(file: InputContainer) -> float:
    return (file.start_time or 0) / _MICROSECONDS


def _duration(file: InputContainer, path: Path) -> float:
    """Return the length; a recording that was cut off doesn't state it."""
    if file.duration is not None and file.duration > 0:
        return file.duration / _MICROSECONDS
    end = 0.0
    with _opened(path) as again:
        for packet in again.demux(video=0):
            if packet.pts is not None:
                shown = packet.pts + (packet.duration or 0)
                end = max(end, float(shown * packet.time_base))
    return max(end - _start(file), 1 / _DEFAULT_RATE)


@dataclass(frozen=True, slots=True)
class Picture:
    """A picture and the moment it appears in the original."""

    moment: float
    frame: av.VideoFrame


class PictureReader:
    """The pictures of a file. Use from one thread at a time."""

    def __init__(self, path: Path) -> None:
        """Open ``path``.

        Raises:
            VideoError: If it can't be read.
        """
        with video_errors(f"open {path.name}"):
            self._file = _opened(path)
        self._stream = self._file.streams.video[0]
        self._stream.codec_context.thread_type = "AUTO"
        self._zero = _start(self._file)
        self._pictures: Iterator[Picture] = self._decoded()
        self._now: Picture | None = None
        self._ahead = next(self._pictures, None)

    def _decoded(self) -> Iterator[Picture]:
        with video_errors("read the video"):
            for frame in self._file.decode(self._stream):
                if frame.time is not None:
                    yield Picture(frame.time - self._zero, _upright(frame))

    def at(self, moment: float) -> Picture | None:
        """Return the picture on screen at ``moment``.

        Raises:
            VideoError: If the file is damaged there.
        """
        now = self._now
        if now is None or not now.moment <= moment < now.moment + _NEAR:
            self._jump(moment)
        while self._ahead is not None and self._ahead.moment <= moment:
            self.following()
        if self._now is None:  # Before the first picture
            self.following()
        return self._now

    @property
    def picture_length(self) -> float:
        """Return how long a picture usually stays."""
        return 1 / _rate(self._stream)

    def peek(self) -> Picture | None:
        """Return what ``following`` would, without going there."""
        return self._ahead

    def following(self) -> Picture | None:
        """Return the next picture, or None after the last."""
        if self._ahead is None:
            return None
        self._now, self._ahead = self._ahead, next(self._pictures, None)
        return self._now

    def _jump(self, moment: float) -> None:
        for back in _STEPS_BACK:
            wanted = max(0.0, moment - back)
            with video_errors("read the video"):
                self._file.seek(
                    int((wanted + self._zero) * _MICROSECONDS), backward=True
                )
            self._pictures = self._decoded()
            self._now, self._ahead = None, next(self._pictures, None)
            if self._ahead is not None and self._ahead.moment <= moment:
                return

    def close(self) -> None:
        """Close the file."""
        self._file.close()


def _upright(frame: av.VideoFrame) -> av.VideoFrame:
    """Return ``frame`` as it should look; phones store a rotation instead."""
    turns = {90: "cclock", -270: "cclock", -90: "clock", 270: "clock"}
    turn = turns.get(frame.rotation)
    half = abs(frame.rotation) == 180  # noqa: PLR2004 - degrees
    if turn is None and not half:
        return frame
    graph = Graph()
    steps = [
        graph.add_buffer(
            width=frame.width,
            height=frame.height,
            format=frame.format,
            time_base=frame.time_base,
        ),
        *(
            [graph.add("hflip"), graph.add("vflip")]
            if half
            else [graph.add("transpose", turn)]
        ),
        graph.add("buffersink"),
    ]
    graph.link_nodes(*steps).configure()
    graph.push(frame)
    turned = graph.pull()
    assert isinstance(turned, av.VideoFrame)  # noqa: S101 - narrows the type
    return turned


@dataclass(frozen=True, slots=True)
class Shown:
    """A picture on the edited video's timeline."""

    seconds: float  # Since the start of the first span
    moment: float  # In the original
    frame: av.VideoFrame


def edited_pictures(reader: PictureReader, spans: Sequence[Span]) -> Iterator[Shown]:
    """Yield the pictures of ``spans``, one span right after the other.

    Each span starts with the picture that was on screen at its start, even if
    that appeared earlier. But what is left of a picture that is about to change
    is skipped, or the end of a cut part would flash up.

    Raises:
        VideoError: If the file is damaged.
    """
    before = 0.0
    for span in spans:
        picture = reader.at(span.start)
        first = reader.peek()
        if (
            picture is not None
            and picture.moment < span.start
            and first is not None
            and first.moment < min(span.end, span.start + reader.picture_length)
        ):
            picture = reader.following()
        fresh = True
        while picture is not None and picture.moment < span.end:
            moment = span.start if fresh else picture.moment
            fresh = False
            yield Shown(before + moment - span.start, moment, picture.frame)
            picture = reader.following()
        before += span.length


class EditedSound:
    """The sound of ``spans``, one right after the other, without drifting."""

    def __init__(self, path: Path, spans: Sequence[Span]) -> None:
        """Open ``path``.

        Raises:
            VideoError: If it can't be read.
        """
        with video_errors(f"open {path.name}"):
            self._file = _opened(path)
        self._zero = _start(self._file)
        self._chunks = self._read(spans)
        self._waiting = bytearray()

    def take(self, frames: int) -> bytes:
        """Return the next ``frames`` samples of 16-bit stereo; fewer at the end.

        Raises:
            VideoError: If the file is damaged.
        """
        wanted = max(0, frames) * FRAME_BYTES
        while len(self._waiting) < wanted:
            chunk = next(self._chunks, None)
            if chunk is None:
                break
            self._waiting += chunk
        taken = bytes(self._waiting[:wanted])
        del self._waiting[:wanted]
        return taken

    def _read(self, spans: Sequence[Span]) -> Iterator[bytes]:
        before = 0.0
        given = 0
        for span in spans:
            before += span.length
            # Rounding the running total keeps many cuts in step with the picture
            count = round(before * SAMPLE_RATE) - given
            given += count
            yield from self._read_one(round(span.start * SAMPLE_RATE), count)

    def _read_one(self, start: int, count: int) -> Iterator[bytes]:
        """Yield exactly ``count`` samples from ``start``, silence in the gaps."""
        at, end = start, start + count
        here: int | None = None  # Where the next decoded sample belongs
        to_stereo = AudioResampler("s16", "stereo", SAMPLE_RATE)
        with video_errors("read the sound"):
            early = max(0.0, start / SAMPLE_RATE - _SOUND_LEAD_IN)
            self._file.seek(int((early + self._zero) * _MICROSECONDS), backward=True)
            for frame in self._file.decode(self._file.streams.audio[0]):
                if frame.time is not None:
                    heard = round((frame.time - self._zero) * SAMPLE_RATE)
                    if here is None or abs(heard - here) > _TOLERANCE:
                        here = heard
                for part in to_stereo.resample(frame):
                    begin = here or 0
                    here = begin + part.samples
                    first, last = max(at, begin), min(end, here)
                    if last <= first:
                        continue
                    yield bytes((first - at) * FRAME_BYTES)
                    data = memoryview(part.planes[0])
                    yield bytes(
                        data[
                            (first - begin) * FRAME_BYTES : (last - begin) * FRAME_BYTES
                        ]
                    )
                    at = last
                if at >= end or (here or 0) >= end:
                    break
        yield bytes((end - at) * FRAME_BYTES)

    def close(self) -> None:
        """Close the file."""
        self._file.close()
