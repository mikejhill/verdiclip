"""Write pictures and sound to a video file as they arrive."""

from __future__ import annotations

from collections.abc import Buffer, Generator
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path
from typing import Final

import av
from av.audio.stream import AudioStream
from av.container import OutputContainer
from av.video.frame import PictureType
from av.video.reformatter import ColorRange, Colorspace
from av.video.stream import VideoStream

from verdiclip.exceptions import RecordingError
from verdiclip.platform.sound import FRAME_BYTES, SAMPLE_RATE
from verdiclip.settings import VideoFormat

_TICKS: Final = 90_000  # Video timestamps per second
_BT709: Final = 1  # FFmpeg's number for the HD color standard
_AUDIO_BIT_RATE: Final = 160_000
# Screen text needs better than the default quality; the presets keep up with
# a 4K screen on a laptop
_H264: Final = {"preset": "superfast", "crf": "21"}
_VP9: Final = {
    "deadline": "realtime",
    "cpu-used": "8",
    "row-mt": "1",
    "crf": "30",
    "b": "0",
}
# Playable up to the last second even if the app or PC dies while recording
_CRASH_SAFE_MP4: Final = {
    "movflags": "hybrid_fragmented",
    "frag_duration": "1000000",  # Microseconds
    "flush_packets": "1",
}
_CRASH_SAFE_MATROSKA: Final = {"cluster_time_limit": "1000", "flush_packets": "1"}


@contextmanager
def recording_errors(doing: str) -> Generator[None]:
    """Turn FFmpeg and file errors into ``RecordingError``."""
    try:
        yield
    except (av.FFmpegError, OSError, ValueError) as err:
        reason = getattr(err, "strerror", None) or str(err)
        msg = f"Could not {doing}: {reason}"
        raise RecordingError(msg) from err


class VideoEncoder:
    """One video file being written. Use from one thread at a time."""

    def __init__(
        self,
        path: Path,
        video_format: VideoFormat,
        size: tuple[int, int],
        frames_per_second: int,
        *,
        sound: bool,
    ) -> None:
        """Create the file.

        Raises:
            RecordingError: If the folder or file can't be written.
        """
        self._size = size
        self._last_tick = -1
        self._sound_frames = 0
        webm = video_format is VideoFormat.WEBM
        with recording_errors(f"create {path}"):
            path.parent.mkdir(parents=True, exist_ok=True)
            self._file: OutputContainer = av.open(
                str(path),
                "w",
                format="matroska" if video_format is VideoFormat.MKV else None,
                options=_CRASH_SAFE_MP4
                if video_format is VideoFormat.MP4
                else _CRASH_SAFE_MATROSKA,
            )
            video = self._file.add_stream(
                "libvpx-vp9" if webm else "libx264",
                rate=frames_per_second,
                options=_VP9 if webm else _H264,
            )
            assert isinstance(video, VideoStream)  # noqa: S101 - narrows the type
            self._video = video
            context = video.codec_context
            context.width, context.height = size
            context.pix_fmt = "yuv420p"
            context.time_base = Fraction(1, _TICKS)
            context.gop_size = 2 * frames_per_second  # Quick to seek in
            context.max_b_frames = 0
            context.colorspace = context.color_primaries = context.color_trc = _BT709
            context.color_range = ColorRange.MPEG
            self._sound: AudioStream | None = None
            if sound:
                audio = self._file.add_stream(
                    "libopus" if webm else "aac", rate=SAMPLE_RATE, layout="stereo"
                )
                assert isinstance(audio, AudioStream)  # noqa: S101 - narrows the type
                audio.codec_context.bit_rate = _AUDIO_BIT_RATE
                self._sound = audio

    @staticmethod
    def new_picture(size: tuple[int, int]) -> av.VideoFrame:
        """Return an empty screen picture to fill."""
        return av.VideoFrame(*size, "bgr0")

    @classmethod
    def row_pixels(cls, size: tuple[int, int]) -> int:
        """Return how long each row of a picture is, padding included."""
        return cls.new_picture(size).planes[0].line_size // 4

    @classmethod
    def picture(cls, size: tuple[int, int], pixels: Buffer) -> av.VideoFrame:
        """Return a picture holding a copy of ``pixels`` (BGRX, padded rows)."""
        frame = cls.new_picture(size)
        frame.planes[0].update(pixels)
        return frame

    def write_picture(self, frame: av.VideoFrame, seconds: float) -> None:
        """Show ``frame`` from ``seconds`` on.

        Raises:
            RecordingError: If encoding or writing fails.
        """
        with recording_errors("write the video"):
            picture = frame.reformat(
                *self._size,
                format="yuv420p",
                dst_colorspace=Colorspace.ITU709,
                dst_color_range=ColorRange.MPEG,
            )
            self._last_tick = max(round(seconds * _TICKS), self._last_tick + 1)
            picture.pts = self._last_tick
            picture.time_base = Fraction(1, _TICKS)
            # A picture from another video says how it was stored there
            picture.pict_type = PictureType.NONE
            self._file.mux(self._video.encode(picture))

    def write_sound(self, samples: bytes) -> None:
        """Append 16-bit stereo ``samples``.

        Raises:
            RecordingError: If encoding or writing fails.
        """
        if self._sound is None or not samples:
            return
        with recording_errors("write the sound"):
            count = len(samples) // FRAME_BYTES
            frame = av.AudioFrame(format="s16", layout="stereo", samples=count)
            frame.planes[0].update(samples)
            frame.sample_rate = SAMPLE_RATE
            frame.time_base = Fraction(1, SAMPLE_RATE)
            frame.pts = self._sound_frames
            self._sound_frames += count
            self._file.mux(self._sound.encode(frame))

    def close(self) -> None:
        """Finish the file.

        Raises:
            RecordingError: If the end of the file can't be written.
        """
        try:
            with recording_errors("finish the video"):
                self._file.mux(self._video.encode(None))
                if self._sound is not None:
                    self._file.mux(self._sound.encode(None))
        finally:
            with recording_errors("finish the video"):
                self._file.close()
