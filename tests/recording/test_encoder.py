"""Video files that players accept."""

from __future__ import annotations

from array import array
from pathlib import Path

import pytest
from tests.recording.fakes import TEAL, Video

from verdiclip.exceptions import RecordingError
from verdiclip.platform.sound import CHANNELS, SAMPLE_RATE
from verdiclip.recording.encoder import VideoEncoder
from verdiclip.settings import VideoFormat

SIZE = (322, 180)  # Rows need padding
# A 480 Hz buzz
SECOND_OF_SOUND = array(
    "h", ([4000] * 50 * CHANNELS + [-4000] * 50 * CHANNELS) * (SAMPLE_RATE // 100)
).tobytes()


def _write(encoder: VideoEncoder, seconds: int) -> None:
    red, green, blue = TEAL
    row = VideoEncoder.row_pixels(SIZE)
    pixels = bytes([blue, green, red, 0]) * (row * SIZE[1])
    for index in range(seconds * 10):
        encoder.write_picture(VideoEncoder.picture(SIZE, pixels), index / 10)
        if index % 10 == 0:
            encoder.write_sound(SECOND_OF_SOUND)


@pytest.mark.parametrize(
    ("video_format", "codecs"),
    [
        (VideoFormat.MP4, ("h264", "aac")),
        (VideoFormat.MKV, ("h264", "aac")),
        (VideoFormat.WEBM, ("vp9", "opus")),
    ],
)
def test_pictures_and_sound_come_back(
    tmp_path: Path, video_format: VideoFormat, codecs: tuple[str, ...]
) -> None:
    """Each format keeps size, color, timing, and sound."""
    path = tmp_path / "new folder" / f"clip.{video_format}"
    encoder = VideoEncoder(path, video_format, SIZE, 10, sound=True)
    _write(encoder, 2)
    encoder.close()

    video = Video.read(path)

    assert video.size == SIZE
    assert video.looks(TEAL), video.color
    assert len(video.times) == 20
    assert video.times[10] == pytest.approx(1, abs=0.05)
    assert video.sound_seconds == pytest.approx(2, abs=0.1)
    assert video.loudness == pytest.approx(4000, abs=400)
    assert all(b in a for a, b in zip(video.codecs, codecs, strict=True))


@pytest.mark.parametrize("video_format", list(VideoFormat))
def test_an_unfinished_file_still_plays(
    tmp_path: Path, video_format: VideoFormat
) -> None:
    """If the PC dies while recording, all but the last seconds survive."""
    path = tmp_path / f"clip.{video_format}"
    encoder = VideoEncoder(path, video_format, SIZE, 10, sound=True)
    _write(encoder, 8)
    survivor = tmp_path / f"survivor.{video_format}"
    survivor.write_bytes(path.read_bytes())
    encoder.close()

    assert len(Video.read(survivor).times) >= 50


def test_times_that_repeat_still_make_a_file(tmp_path: Path) -> None:
    """Pictures closer together than a clock tick are not an error."""
    path = tmp_path / "clip.mp4"
    encoder = VideoEncoder(path, VideoFormat.MP4, SIZE, 30, sound=False)
    pixels = bytes(VideoEncoder.row_pixels(SIZE) * SIZE[1] * 4)
    for _ in range(3):
        encoder.write_picture(VideoEncoder.picture(SIZE, pixels), 0)
    encoder.write_sound(SECOND_OF_SOUND)  # No track for it
    encoder.close()

    video = Video.read(path)
    assert len(video.times) == 3
    assert video.sound_seconds == 0


def test_a_folder_that_cannot_exist_is_explained(tmp_path: Path) -> None:
    """The error names the file."""
    (tmp_path / "file").write_text("")

    with pytest.raises(RecordingError, match="Could not create"):
        VideoEncoder(
            tmp_path / "file" / "clip.mp4", VideoFormat.MP4, SIZE, 30, sound=False
        )
