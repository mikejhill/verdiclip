"""Playing with sound, without, and when things go wrong."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QColor
from pytestqt.qtbot import QtBot
from tests.video.samples import BLUE, GREEN, FakeSpeakers, make_video, near

from verdiclip.platform.sound import FRAME_BYTES, SAMPLE_RATE
from verdiclip.video.edits import Edits, Span
from verdiclip.video.player import Player

type PlayerFactory = Callable[[FakeSpeakers | None], Player]


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return three seconds: red, green, blue."""
    return make_video(tmp_path_factory.mktemp("player") / "clip.mp4")


@pytest.fixture
def make_player(qtbot: QtBot, clip: Path) -> Iterator[PlayerFactory]:
    """Return a factory for players that close after the test."""
    del qtbot
    players: list[Player] = []

    def factory(speakers: FakeSpeakers | None) -> Player:
        players.append(Player(clip, speakers, has_sound=True))
        return players[-1]

    yield factory
    for player in players:
        player.close()


def _color(player: Player) -> tuple[int, int, int]:
    image = player.picture
    pixel = QColor(image.pixel(image.width() // 2, image.height() // 2))
    return pixel.red(), pixel.green(), pixel.blue()


def test_seek_shows_the_picture_at_the_asked_size(
    qtbot: QtBot, make_player: PlayerFactory
) -> None:
    """The latest of many seeks wins."""
    player = make_player(None)
    player.resize(QSize(80, 60))
    for moment in (0.1, 2.9, 0.4, 1.5):
        player.seek(moment)
    qtbot.waitUntil(lambda: player.moment == 1.5, timeout=5000)
    assert player.picture.size() == QSize(80, 60)
    assert near(_color(player), GREEN)
    assert not player.playing


@pytest.mark.parametrize("missing", [False, True], ids=["sound", "no-speakers"])
def test_plays_kept_parts_in_real_time(
    qtbot: QtBot, make_player: PlayerFactory, *, missing: bool
) -> None:
    """The cut part is skipped, in picture and sound."""
    speakers = FakeSpeakers(missing=missing)
    player = make_player(speakers)
    moments: list[float] = []
    player.pictured.connect(lambda: moments.append(player.moment))
    edits = Edits.none(3).cut(Span(0.5, 2.6))
    began = time.perf_counter()
    with qtbot.waitSignal(player.ended, timeout=10_000):
        player.play(edits, 0)
        assert player.playing

    assert time.perf_counter() - began >= 0.9
    qtbot.waitUntil(lambda: not player.playing)
    assert not any(0.55 < moment < 2.55 for moment in moments)
    assert near(_color(player), BLUE)
    if not missing:
        (speaker,) = speakers.opened
        assert len(speaker.heard) == round(0.9 * SAMPLE_RATE) * FRAME_BYTES
        assert speaker.closed


def test_muted_video_opens_no_speaker(qtbot: QtBot, make_player: PlayerFactory) -> None:
    """Nothing is played that won't be saved."""
    speakers = FakeSpeakers()
    player = make_player(speakers)
    with qtbot.waitSignal(player.ended, timeout=10_000):
        player.play(Edits.none(3).with_sound(muted=True), 2.7)
    assert speakers.opened == []


def test_unplugged_headphones_dont_stop_the_picture(
    qtbot: QtBot, make_player: PlayerFactory
) -> None:
    """The video plays on, silently."""
    speakers = FakeSpeakers()
    player = make_player(speakers)
    with qtbot.waitSignal(player.ended, timeout=10_000):
        player.play(Edits.none(3), 2.0)
        qtbot.waitUntil(lambda: player.moment > 2.2, timeout=5000)
        speakers.opened[0].unplugged = True
    assert speakers.opened[0].closed
    assert player.moment > 2.8


def test_pause_silences_at_once(qtbot: QtBot, make_player: PlayerFactory) -> None:
    """Seeking stops the sound and stays on that picture."""
    speakers = FakeSpeakers()
    player = make_player(speakers)
    player.play(Edits.none(3), 0)
    qtbot.waitUntil(lambda: player.moment > 0.2, timeout=5000)
    player.seek(1.5)
    qtbot.waitUntil(lambda: speakers.opened[0].closed, timeout=5000)
    qtbot.waitUntil(lambda: player.moment == 1.5, timeout=5000)
    qtbot.wait(150)
    assert player.moment == 1.5


def test_a_damaged_file_is_reported(qtbot: QtBot, tmp_path: Path) -> None:
    """The window hears why nothing shows."""
    path = tmp_path / "bad.mp4"
    path.write_bytes(b"nonsense")
    player = Player(path, None, has_sound=False)
    messages: list[str] = []
    player.failed.connect(messages.append)
    player.seek(0)
    qtbot.waitUntil(lambda: bool(messages), timeout=5000)
    player.close()
    assert "bad.mp4" in messages[0]
