"""Reading pictures and sound at any moment."""

from __future__ import annotations

from array import array
from itertools import pairwise
from pathlib import Path

import av
import pytest
from tests.video.samples import BLUE, GREEN, RED, SIZE, color_of, make_video, near

from verdiclip.exceptions import VideoError
from verdiclip.platform.sound import FRAME_BYTES, SAMPLE_RATE
from verdiclip.video.edits import Span
from verdiclip.video.media import (
    EditedSound,
    PictureReader,
    VideoInfo,
    edited_pictures,
)


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return three seconds: red, green, blue, each louder."""
    return make_video(tmp_path_factory.mktemp("media") / "clip.mp4")


def test_info(clip: Path) -> None:
    """The basics are right."""
    info = VideoInfo.read(clip)
    assert info.size == SIZE
    assert info.duration == pytest.approx(3, abs=0.1)
    assert info.frames_per_second == pytest.approx(20, abs=1)
    assert info.has_sound


def test_a_file_cut_off_by_a_crash_still_has_a_length(tmp_path: Path) -> None:
    """Such a file doesn't say how long it is."""
    partial = tmp_path / "partial.mkv"
    whole = make_video(tmp_path / "whole.mkv").read_bytes()
    partial.write_bytes(whole[: len(whole) * 2 // 3])
    info = VideoInfo.read(partial)
    assert 0.5 < info.duration <= 3.1
    reader = PictureReader(partial)
    assert reader.at(0.2) is not None
    reader.close()


@pytest.mark.parametrize(
    ("moment", "color"),
    [(0, RED), (2.5, BLUE), (1.5, GREEN), (1.7, GREEN), (0.5, RED), (99, BLUE)],
)
def test_finds_the_picture_at_a_moment(
    clip: Path, moment: float, color: tuple[int, int, int]
) -> None:
    """Jumping back and forth shows what was there."""
    reader = PictureReader(clip)
    for target in (1.2, moment):
        picture = reader.at(target)
    reader.close()
    assert picture is not None
    assert near(color_of(picture.frame), color)
    assert picture.moment <= max(moment, 0.05)


def test_spans_play_one_after_the_other(clip: Path) -> None:
    """Edited time has no gap where a part is cut."""
    reader = PictureReader(clip)
    shown = list(edited_pictures(reader, [Span(0.5, 0.8), Span(2.2, 2.6)]))
    reader.close()

    assert shown[0].seconds == 0
    assert shown[-1].seconds == pytest.approx(0.65, abs=0.05)
    steps = [b.seconds - a.seconds for a, b in pairwise(shown)]
    assert max(steps) < 0.08
    assert near(color_of(shown[0].frame), RED)
    assert near(color_of(shown[-1].frame), BLUE)


def test_sound_of_spans_is_exactly_as_long(clip: Path) -> None:
    """Sound is cut to the sample, and silent where there is none."""
    sound = EditedSound(clip, [Span(0.25, 0.75), Span(2.25, 2.75), Span(4, 4.5)])
    quiet = sound.take(SAMPLE_RATE // 2)
    loud = sound.take(SAMPLE_RATE // 2)
    beyond = sound.take(SAMPLE_RATE)
    assert sound.take(10) == b""
    sound.close()

    assert len(quiet) == len(loud) == len(beyond) == SAMPLE_RATE // 2 * FRAME_BYTES
    assert _loudness(quiet) == pytest.approx(1000, rel=0.3)
    assert _loudness(loud) == pytest.approx(9000, rel=0.3)
    assert not any(beyond)


def _loudness(samples: bytes) -> float:
    levels = array("h", samples)
    return sum(map(abs, levels)) / len(levels)


@pytest.mark.parametrize("content", [b"not a video", b""], ids=["text", "empty"])
def test_other_files_are_refused(tmp_path: Path, content: bytes) -> None:
    """The reason names the file."""
    path = tmp_path / "notes.mp4"
    path.write_bytes(content)
    with pytest.raises(VideoError, match=r"notes\.mp4"):
        VideoInfo.read(path)
    with pytest.raises(VideoError, match=r"notes\.mp4"):
        PictureReader(path)


def test_sound_alone_is_refused(tmp_path: Path) -> None:
    """A song has nothing to show."""
    path = tmp_path / "song.mp4"
    with av.open(str(path), "w") as file:
        stream = file.add_stream("aac", rate=SAMPLE_RATE, layout="stereo")
        frame = av.AudioFrame(format="fltp", layout="stereo", samples=1024)
        frame.sample_rate = SAMPLE_RATE
        frame.pts = 0
        for plane in frame.planes:
            plane.update(bytes(plane.buffer_size))
        file.mux(stream.encode(frame))
        file.mux(stream.encode(None))
    with pytest.raises(VideoError, match="has no video"):
        VideoInfo.read(path)


@pytest.mark.parametrize(
    ("degrees", "size"), [(90, (120, 160)), (-90, (120, 160)), (180, (160, 120))]
)
def test_phone_videos_are_turned_upright(
    clip: Path, tmp_path: Path, degrees: int, size: tuple[int, int]
) -> None:
    """Phones store how to turn the picture instead of turning it."""
    turned = tmp_path / "phone.mp4"
    with av.open(str(clip)) as source, av.open(str(turned), "w") as target:
        video = source.streams.video[0]
        stream = target.add_stream_from_template(video)
        stream.set_display_rotation(degrees)
        for packet in source.demux(video):
            if packet.dts is not None:
                packet.stream = stream
                target.mux(packet)

    info = VideoInfo.read(turned)
    reader = PictureReader(turned)
    picture = reader.at(0)
    reader.close()

    assert info.size == size
    assert picture is not None
    assert (picture.frame.width, picture.frame.height) == size
