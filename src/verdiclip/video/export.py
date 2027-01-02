"""Save an edited video as a new file."""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable, Iterator
from enum import StrEnum
from fractions import Fraction
from pathlib import Path
from typing import Final

import av
from av.filter import Graph
from av.video.stream import VideoStream
from PySide6.QtCore import QObject, Signal

from verdiclip.exceptions import AppError
from verdiclip.platform.sound import SAMPLE_RATE
from verdiclip.recording.encoder import VideoEncoder
from verdiclip.settings import VideoFormat
from verdiclip.video.edits import Edits
from verdiclip.video.media import (
    EditedSound,
    PictureReader,
    Shown,
    VideoInfo,
    edited_pictures,
    video_errors,
)

logger = logging.getLogger(__name__)

# GIF has no real compression: fewer, smaller pictures keep files usable
GIF_RATE: Final = 12.5  # A whole number of GIF's hundredths of a second apart
GIF_LONGEST_SIDE: Final = 1280
_GIF_TICKS: Final = 100
_PALETTE_PICTURES: Final = 60  # Enough to choose the 256 colors from


class ExportFormat(StrEnum):
    """File types to save a video as."""

    MP4 = "mp4"
    WEBM = "webm"
    MKV = "mkv"
    GIF = "gif"


class _CancelledError(Exception):
    """The user changed their mind."""


def _even(size: tuple[int, int]) -> tuple[int, int]:
    """Return ``size`` with the even sides video needs."""
    return max(2, size[0] // 2 * 2), max(2, size[1] // 2 * 2)


def gif_size(size: tuple[int, int]) -> tuple[int, int]:
    """Return ``size``, made smaller if it is too large for a GIF."""
    scale = min(1.0, GIF_LONGEST_SIDE / max(size))
    return max(1, round(size[0] * scale)), max(1, round(size[1] * scale))


class _Writer:
    """Writes one file, telling how far it is."""

    def __init__(
        self,
        source: Path,
        info: VideoInfo,
        edits: Edits,
        step: Callable[[float], None],
    ) -> None:
        self._source, self._info, self._edits = source, info, edits
        self._step = step  # Takes the share that is done; raises to stop

    def write_video(self, path: Path, video_format: VideoFormat) -> None:
        """Write the kept parts, with their sound."""
        edits, info = self._edits, self._info
        sound = (
            EditedSound(self._source, edits.kept)
            if info.has_sound and not edits.muted
            else None
        )
        with contextlib.closing(PictureReader(self._source)) as reader:
            encoder = VideoEncoder(
                path,
                video_format,
                _even(info.size),
                max(1, round(info.frames_per_second)),
                sound=sound is not None,
            )
            heard = 0

            def write_sound(until: float) -> None:
                nonlocal heard
                if sound is not None:
                    wanted = round(until * SAMPLE_RATE) - heard
                    heard += wanted
                    encoder.write_sound(sound.take(wanted))

            try:
                last: Shown | None = None
                for last in edited_pictures(reader, edits.kept):
                    self._step(last.seconds / edits.length)
                    write_sound(last.seconds)
                    encoder.write_picture(last.frame, last.seconds)
                write_sound(edits.length)
                # A still end has to last as long as it did
                end = edits.length - 1 / info.frames_per_second
                if last is not None and last.seconds < end:
                    encoder.write_picture(last.frame, end)
            finally:
                encoder.close()
                if sound is not None:
                    sound.close()

    def write_gif(self, path: Path) -> None:
        """Write the kept parts as an endless animation."""
        size = gif_size(self._info.size)
        count = max(1, round(self._edits.length * GIF_RATE))
        every = max(1, count // _PALETTE_PICTURES)
        with (
            contextlib.closing(PictureReader(self._source)) as reader,
            video_errors("write the animation"),
        ):
            palette = self._palette(self._sampled(reader, size, range(0, count, every)))
            graph = Graph()
            tick = Fraction(1, _GIF_TICKS)
            pictures = graph.add_buffer(
                width=size[0], height=size[1], format="rgb24", time_base=tick
            )
            colors = graph.add_buffer(
                width=palette.width,
                height=palette.height,
                format=palette.format,
                time_base=tick,
            )
            use = graph.add("paletteuse", "dither=sierra2_4a:diff_mode=rectangle")
            sink = graph.add("buffersink")
            pictures.link_to(use, 0, 0)
            colors.link_to(use, 0, 1)
            use.link_to(sink)
            graph.configure()
            palette.pts, palette.time_base = 0, tick
            colors.push(palette)
            colors.push(None)
            with av.open(str(path), "w", format="gif") as file:
                stream = file.add_stream("gif", rate=Fraction(GIF_RATE))
                assert isinstance(stream, VideoStream)  # noqa: S101 - narrows the type
                stream.codec_context.width, stream.codec_context.height = size
                stream.codec_context.pix_fmt = "pal8"
                stream.codec_context.time_base = tick

                def drain() -> None:
                    with contextlib.suppress(av.BlockingIOError, av.EOFError):
                        while True:
                            ready = sink.pull()
                            assert isinstance(ready, av.VideoFrame)  # noqa: S101
                            file.mux(stream.encode(ready))

                for index, frame in enumerate(
                    self._sampled(reader, size, range(count))
                ):
                    self._step(index / count)
                    frame.pts = round(index * _GIF_TICKS / GIF_RATE)
                    frame.time_base = tick
                    pictures.push(frame)
                    drain()
                pictures.push(None)
                drain()
                file.mux(stream.encode(None))

    def _sampled(
        self, reader: PictureReader, size: tuple[int, int], indexes: range
    ) -> Iterator[av.VideoFrame]:
        """Yield the pictures on screen at each of ``indexes``, evenly spaced."""
        for index in indexes:
            self._step(0.0)
            shown = reader.at(self._edits.original_moment(index / GIF_RATE))
            if shown is not None:
                yield shown.frame.reformat(*size, "rgb24")

    @staticmethod
    def _palette(pictures: Iterator[av.VideoFrame]) -> av.VideoFrame:
        """Return the 256 colors that suit ``pictures`` best."""
        graph: Graph | None = None
        for number, picture in enumerate(pictures):
            if graph is None:
                graph = Graph()
                graph.link_nodes(
                    graph.add_buffer(
                        width=picture.width,
                        height=picture.height,
                        format="rgb24",
                        time_base=Fraction(1, _GIF_TICKS),
                    ),
                    graph.add("palettegen"),
                    graph.add("buffersink"),
                ).configure()
            picture.pts, picture.time_base = number, Fraction(1, _GIF_TICKS)
            graph.push(picture)
        if graph is None:
            msg = "there are no pictures"
            raise ValueError(msg)
        graph.push(None)
        palette = graph.pull()
        assert isinstance(palette, av.VideoFrame)  # noqa: S101 - narrows the type
        return palette


class Export(QObject):
    """Saves a video on a thread of its own.

    The file appears under its name only once it is complete. ``finished``
    comes with the complete file still under ``part``; ``commit`` names it, so
    the window can first let go of an original that is being replaced.
    """

    progressed = Signal(float)  # From 0 to 1
    finished = Signal()
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, source: Path, info: VideoInfo, edits: Edits, path: Path) -> None:
        """Prepare to save ``edits`` of ``source`` as ``path``.

        Raises:
            ValueError: If the name doesn't end in a known type.
        """
        super().__init__()
        self._format = ExportFormat(path.suffix.lower().lstrip("."))
        self._path = path
        self._part = path.with_name(f"{path.stem}.part{path.suffix}")
        self._cancel = threading.Event()
        self._percent = -1
        self._writer = _Writer(source, info, edits, self._on_step)
        self._thread = threading.Thread(
            target=self._run, name="video-export", daemon=True
        )

    @property
    def path(self) -> Path:
        """Return the file being made."""
        return self._path

    def start(self) -> None:
        """Begin; signals say how it goes."""
        self._thread.start()

    def cancel(self) -> None:
        """Stop, and leave nothing behind."""
        self._cancel.set()

    def wait(self) -> None:
        """Return once the thread has ended."""
        self._thread.join()

    def commit(self) -> None:
        """Give the finished file its name.

        Raises:
            VideoError: If the name is taken by a file that is in use.
        """
        with video_errors(f"save {self._path}"):
            self._part.replace(self._path)

    def discard(self) -> None:
        """Delete what was written."""
        with contextlib.suppress(OSError):
            self._part.unlink(missing_ok=True)

    def _on_step(self, share: float) -> None:
        if self._cancel.is_set():
            raise _CancelledError
        percent = int(share * 100)
        if percent > self._percent:
            self._percent = percent
            self.progressed.emit(share)

    def _run(self) -> None:
        try:
            if self._format is ExportFormat.GIF:
                self._writer.write_gif(self._part)
            else:
                self._writer.write_video(self._part, VideoFormat(self._format.value))
            self._on_step(1.0)
        except _CancelledError:
            self.discard()
            self.cancelled.emit()
        except AppError as err:
            self.discard()
            self.failed.emit(str(err))
        except Exception as err:
            logger.exception("Could not save a video")
            self.discard()
            self.failed.emit(f"Could not save the video: {err}")
        else:
            self.finished.emit()
