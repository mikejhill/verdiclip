"""Saving the edited video."""

from __future__ import annotations

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot
from tests.recording.fakes import Video
from tests.video.samples import BLUE, GREEN, RED, colors_in, make_video, near

from verdiclip.video import export as export_module
from verdiclip.video.edits import Edits, Span
from verdiclip.video.export import Export, gif_size
from verdiclip.video.media import VideoInfo

CUT = Span(1, 2)  # The green second


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return three seconds: red, green, blue, each louder."""
    return make_video(tmp_path_factory.mktemp("export") / "clip.mp4")


def _export(qtbot: QtBot, clip: Path, edits: Edits, path: Path) -> Export:
    export = Export(clip, VideoInfo.read(clip), edits, path)
    with qtbot.waitSignal(export.finished, timeout=20_000):
        export.start()
    assert not path.exists()  # Only under its name once committed
    export.commit()
    assert list(path.parent.iterdir()) == [path]
    return export


@pytest.mark.parametrize("suffix", ["mp4", "webm", "mkv"])
def test_cut_part_is_gone_from_picture_and_sound(
    qtbot: QtBot, clip: Path, tmp_path: Path, suffix: str
) -> None:
    """What is left plays without a gap."""
    path = tmp_path / f"out.{suffix}"
    edits = Edits.none(VideoInfo.read(clip).duration).cut(CUT)
    _export(qtbot, clip, edits, path)

    colors = colors_in(path)
    video = Video.read(path)
    assert near(colors[0], RED)
    assert near(colors[-1], BLUE)
    assert not any(near(c, GREEN) for c in colors[2:-2])
    assert video.sound_seconds == pytest.approx(edits.length, abs=0.1)
    assert video.times[-1] == pytest.approx(edits.length, abs=0.15)
    assert video.loudness > 4000


def test_muted_video_has_no_sound(qtbot: QtBot, clip: Path, tmp_path: Path) -> None:
    """Not even a silent track."""
    edits = Edits.none(3).with_sound(muted=True)
    _export(qtbot, clip, edits, tmp_path / "out.mp4")
    assert Video.read(tmp_path / "out.mp4").codecs == ("h264",)


def test_gif_plays_at_the_right_speed(qtbot: QtBot, clip: Path, tmp_path: Path) -> None:
    """A GIF shows the same parts for the same time."""
    path = tmp_path / "out.gif"
    _export(qtbot, clip, Edits.none(3).cut(CUT), path)

    colors = colors_in(path)
    assert near(colors[0], RED)
    assert near(colors[-1], BLUE)
    assert not any(near(c, GREEN) for c in colors[2:])
    assert Video.read(path).times[-1] == pytest.approx(1.92, abs=0.05)


def test_large_gifs_are_made_smaller() -> None:
    """The longer side is limited, the shape is kept."""
    assert gif_size((2560, 1440)) == (1280, 720)
    assert gif_size((400, 300)) == (400, 300)


@pytest.mark.parametrize("suffix", ["mp4", "gif"])
def test_cancel_leaves_nothing(
    qtbot: QtBot, clip: Path, tmp_path: Path, suffix: str
) -> None:
    """A half written file is deleted."""
    export = Export(
        clip, VideoInfo.read(clip), Edits.none(3), tmp_path / f"out.{suffix}"
    )
    with qtbot.waitSignal(export.cancelled, timeout=20_000):
        export.cancel()
        export.start()
    export.wait()
    assert list(tmp_path.iterdir()) == []


def test_failure_leaves_an_existing_file_alone(
    qtbot: QtBot, tmp_path: Path, clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file being replaced survives, whatever goes wrong."""
    path = tmp_path / "out.mp4"
    path.write_bytes(b"precious")

    def explode(*_args: object, **_kwargs: object) -> None:
        msg = "boom"
        raise RuntimeError(msg)

    monkeypatch.setattr(export_module, "VideoEncoder", explode)
    export = Export(clip, VideoInfo.read(clip), Edits.none(3), path)
    with qtbot.waitSignal(export.failed, timeout=20_000) as failed:
        export.start()
    assert failed.args is not None
    assert "boom" in str(failed.args[0])
    assert path.read_bytes() == b"precious"


def test_missing_folder_is_explained(qtbot: QtBot, tmp_path: Path, clip: Path) -> None:
    """A damaged or missing source ends in a message, not a crash."""
    gone = tmp_path / "gone.mp4"
    export = Export(gone, VideoInfo.read(clip), Edits.none(3), tmp_path / "out.mp4")
    with qtbot.waitSignal(export.failed, timeout=20_000) as failed:
        export.start()
    assert failed.args is not None
    assert "gone.mp4" in str(failed.args[0])


def test_unknown_types_are_refused(clip: Path, tmp_path: Path) -> None:
    """Only what can be written is accepted."""
    with pytest.raises(ValueError, match="xyz"):
        Export(clip, VideoInfo.read(clip), Edits.none(3), tmp_path / "out.xyz")
