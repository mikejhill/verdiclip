"""One recording from start to file, over pretend devices."""

from __future__ import annotations

import errno
import time
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot
from tests.recording.fakes import TEAL, FakeDevices, Video

from verdiclip.exceptions import RecordingError
from verdiclip.geometry import Rect
from verdiclip.recording.encoder import VideoEncoder
from verdiclip.recording.models import RecordingPlan, RecordingResult, SoundSource
from verdiclip.recording.recorder import Recorder

AREA = Rect(-50, 20, 320, 200)


def _plan(path: Path, *sounds: SoundSource) -> RecordingPlan:
    return RecordingPlan(AREA, path / "clip.mp4", sounds=sounds)


def _finish(qtbot: QtBot, recorder: Recorder) -> RecordingResult:
    with qtbot.waitSignal(recorder.finished, timeout=10_000) as done:
        recorder.stop()
    result = done.args[0] if done.args else None
    assert isinstance(result, RecordingResult)
    assert recorder.wait(5)
    return result


def _start(qtbot: QtBot, recorder: Recorder) -> None:
    with qtbot.waitSignal(recorder.started, timeout=10_000):
        recorder.start()


def test_records_screen_and_both_sounds(qtbot: QtBot, tmp_path: Path) -> None:
    """The file is as long as the recording, in picture and in sound."""
    devices = FakeDevices()
    recorder = Recorder(
        _plan(tmp_path, SoundSource.SYSTEM, SoundSource.MICROPHONE), devices
    )
    assert recorder.paused
    _start(qtbot, recorder)
    assert not recorder.paused
    qtbot.wait(1000)

    result = _finish(qtbot, recorder)

    assert result.warning == ""
    assert result.seconds == pytest.approx(recorder.elapsed)
    video = Video.read(result.path)
    assert devices.areas == [AREA]
    assert video.size == (320, 200)
    assert video.looks(TEAL), video.color
    assert video.times[-1] == pytest.approx(result.seconds, abs=0.15)
    assert video.sound_seconds == pytest.approx(result.seconds, abs=0.15)
    assert video.loudness == pytest.approx(8000, abs=800)
    assert all(each.closed for each in devices.screens)
    assert all(each.closed for each in devices.sounds.values())


def test_a_pause_is_left_out(qtbot: QtBot, tmp_path: Path) -> None:
    """Paused time is in neither the picture nor the sound."""
    recorder = Recorder(_plan(tmp_path, SoundSource.SYSTEM), FakeDevices())
    _start(qtbot, recorder)
    qtbot.wait(300)
    recorder.pause()
    qtbot.wait(900)
    recorder.resume()
    qtbot.wait(300)

    result = _finish(qtbot, recorder)

    assert 0.5 < result.seconds < 1.1
    video = Video.read(result.path)
    assert video.times[-1] < 1.2
    assert video.sound_seconds < 1.2
    recorder.resume()
    assert recorder.paused  # Stopped for good


def test_a_locked_screen_holds_the_last_picture(qtbot: QtBot, tmp_path: Path) -> None:
    """Locking the PC neither ends nor shortens the recording."""
    devices = FakeDevices()
    recorder = Recorder(_plan(tmp_path), devices)
    _start(qtbot, recorder)
    qtbot.wait(300)
    devices.locked = True
    qtbot.wait(700)

    result = _finish(qtbot, recorder)

    video = Video.read(result.path)
    assert result.warning == ""
    assert video.times[-1] == pytest.approx(result.seconds, abs=0.15)
    assert video.codecs == ("h264",)


def test_sound_keeps_being_written_while_the_screen_is_locked(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A long lock doesn't pile up sound in memory."""
    written: list[int] = []
    write = VideoEncoder.write_sound
    monkeypatch.setattr(
        VideoEncoder,
        "write_sound",
        lambda self, samples: (written.append(len(samples)), write(self, samples))[1],
    )
    devices = FakeDevices()
    recorder = Recorder(_plan(tmp_path, SoundSource.MICROPHONE), devices)
    _start(qtbot, recorder)
    qtbot.wait(200)
    devices.locked = True
    qtbot.wait(100)
    before = len(written)

    qtbot.wait(1300)
    while_locked = written[before:]
    result = _finish(qtbot, recorder)

    assert len(while_locked) >= 2
    assert all(while_locked)
    video = Video.read(result.path)
    assert video.sound_seconds == pytest.approx(result.seconds, abs=0.15)


@pytest.mark.parametrize(
    ("devices", "reason"),
    [
        (FakeDevices(locked=True), "doesn't let VerdiClip see the screen"),
        (FakeDevices(broken_screen=True), "monitor on fire"),
        (
            FakeDevices(missing={SoundSource.MICROPHONE: "There is no microphone"}),
            "There is no microphone",
        ),
    ],
    ids=["locked", "broken", "no-microphone"],
)
def test_nothing_is_recorded_when_a_device_fails(
    qtbot: QtBot, tmp_path: Path, devices: FakeDevices, reason: str
) -> None:
    """The reason is reported, no file is left, and devices are released."""
    recorder = Recorder(
        _plan(tmp_path, SoundSource.SYSTEM, SoundSource.MICROPHONE), devices
    )
    with qtbot.waitSignal(recorder.failed, timeout=10_000) as failed:
        recorder.start()

    assert failed.args is not None
    assert reason in str(failed.args[0])
    assert list(tmp_path.iterdir()) == []
    assert all(each.closed for each in devices.screens)
    assert all(each.closed for each in devices.sounds.values())


@pytest.mark.parametrize("step", ["write_picture", "close"])
def test_a_full_disk_ends_the_recording_and_keeps_it(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """It stops by itself and says why."""
    original = getattr(VideoEncoder, step)
    calls = []

    def fail_later(self: VideoEncoder, *args: object) -> None:
        calls.append(step)
        if step == "close" or len(calls) > 5:
            original(self, *args)
            msg = "Could not write the video: No space left on device"
            raise RecordingError(msg) from OSError(errno.ENOSPC, "full")
        original(self, *args)

    monkeypatch.setattr(VideoEncoder, step, fail_later)
    recorder = Recorder(_plan(tmp_path), FakeDevices())
    with qtbot.waitSignal(recorder.finished, timeout=10_000) as done:
        recorder.start()
        if step == "close":
            qtbot.waitUntil(lambda: not recorder.paused)
            recorder.stop()

    assert done.args is not None
    result = done.args[0]
    assert isinstance(result, RecordingResult)
    assert "No space left" in result.warning
    assert result.path.exists()


def test_a_screen_that_breaks_midway_keeps_the_start(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """An unexpected error ends the recording like a stop, with a warning."""
    devices = FakeDevices()
    recorder = Recorder(_plan(tmp_path), devices)
    _start(qtbot, recorder)
    qtbot.wait(300)
    with qtbot.waitSignal(recorder.finished, timeout=10_000) as done:
        devices.broken_screen = True

    assert done.args is not None
    result = done.args[0]
    assert isinstance(result, RecordingResult)
    assert "monitor on fire" in result.warning
    assert Video.read(result.path).times


def test_slow_encoding_drops_pictures_not_time(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A PC too slow for the frame rate gets fewer pictures at the right times."""
    original = VideoEncoder.write_picture

    def slow(self: VideoEncoder, *args: object) -> None:
        time.sleep(0.15)
        original(self, *args)  # ty: ignore[invalid-argument-type]

    monkeypatch.setattr(VideoEncoder, "write_picture", slow)
    recorder = Recorder(_plan(tmp_path, SoundSource.SYSTEM), FakeDevices())
    _start(qtbot, recorder)
    qtbot.wait(1200)

    result = _finish(qtbot, recorder)

    video = Video.read(result.path)
    assert len(video.times) < 20
    assert video.times[-1] == pytest.approx(result.seconds, abs=0.15)
    assert video.sound_seconds == pytest.approx(result.seconds, abs=0.15)
