"""Journeys through the video window: play, cut, mute, save (UX-VID-*)."""

from __future__ import annotations

import logging
import shutil
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QFileDialog
from pytestqt.qtbot import QtBot
from tests.recording.fakes import FakeDevices, Video
from tests.ux.test_app_journeys import App, AppFactory
from tests.ux.test_app_journeys import make_app as _make_app
from tests.ux.test_recording_journeys import Director
from tests.video.samples import BLUE, GREEN, RED, FakeSpeakers, make_video, near

from verdiclip.editor.close_prompt import CloseChoice, ClosePrompt
from verdiclip.recording.bar import BarState
from verdiclip.settings import Theme
from verdiclip.shell.theme import ThemeManager
from verdiclip.video.edits import Span
from verdiclip.video.timeline import Timeline, precise_time
from verdiclip.video.window import VideoWindow

make_app = _make_app

CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture(scope="module")
def sample(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return three seconds: red, green, blue, each louder."""
    return make_video(tmp_path_factory.mktemp("sample") / "clip.mp4")


@pytest.fixture
def clip(sample: Path, tmp_path: Path) -> Path:
    """Return a copy this test may overwrite."""
    folder = tmp_path / "clips"
    folder.mkdir()
    return Path(shutil.copy(sample, folder / "clip.mp4"))


class Cutter:
    """Edits a video the way a person would."""

    def __init__(
        self, qtbot: QtBot, app: App, clip: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._qtbot, self._monkeypatch = qtbot, monkeypatch
        self.app, self.clip = app, clip
        app.controller.open_image(clip)

    @property
    def window(self) -> VideoWindow:
        """Return the only video window."""
        (window,) = self.app.controller.videos.windows
        return window

    @property
    def timeline(self) -> Timeline:
        """Return its timeline."""
        return self.window.timeline

    def press(
        self,
        key: Qt.Key,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        """Press a key in the window."""
        self.window.activateWindow()
        QTest.keyClick(self.window, key, modifiers)

    def button(self, name: str) -> QAbstractButton:
        """Return the button called ``name``."""
        return next(
            b
            for b in self.window.findChildren(QAbstractButton)
            if name in {b.text(), b.accessibleName()}
        )

    def click(self, name: str) -> None:
        """Click the button called ``name``."""
        QTest.mouseClick(self.button(name), Qt.MouseButton.LeftButton)

    def at(self, moment: float) -> QPoint:
        """Return where ``moment`` is on the timeline."""
        return QPoint(round(self.timeline.x_of(moment)), 30)

    def drag(self, start: float, end: float) -> None:
        """Drag from one moment to another."""
        left = Qt.MouseButton.LeftButton
        QTest.mousePress(self.timeline, left, pos=self.at(start))
        QTest.mouseMove(self.timeline, self.at((start + end) / 2))
        QTest.mouseMove(self.timeline, self.at(end))
        QTest.mouseRelease(self.timeline, left, pos=self.at(end))

    def color(self) -> tuple[int, int, int]:
        """Return the color in the middle of the picture."""
        screen = self.window.screen_view
        pixel = screen.grab().toImage().pixelColor(screen.rect().center())
        return pixel.red(), pixel.green(), pixel.blue()

    def wait_for_color(self, color: tuple[int, int, int]) -> None:
        """Wait until the picture shows ``color``."""
        self._qtbot.waitUntil(lambda: near(self.color(), color), timeout=5000)

    def name_file(self, path: Path | None) -> None:
        """Answer the next Save as dialog."""
        self._monkeypatch.setattr(
            QFileDialog,
            "getSaveFileName",
            lambda *args: (str(path or ""), args[-1]),
        )

    def save(self, path: Path) -> None:
        """Save as ``path`` and wait for the file."""
        self.name_file(path)
        self.press(Qt.Key.Key_S, CTRL)
        self._qtbot.waitUntil(lambda: not self.window.saving, timeout=20_000)


@pytest.fixture
def speakers() -> FakeSpeakers:
    """Return pretend speakers."""
    return FakeSpeakers()


@pytest.fixture
def cutter(
    qtbot: QtBot,
    make_app: AppFactory,
    clip: Path,
    speakers: FakeSpeakers,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Cutter]:
    """Return someone with a video open."""
    cutter = Cutter(qtbot, make_app(playback=speakers), clip, monkeypatch)
    yield cutter
    cutter.app.controller.videos.shutdown()


class TestOpening:
    """UX-VID-01."""

    def test_a_video_opens_once(self, cutter: Cutter) -> None:
        """UX-VID-01: opening it again shows the same window, paused at the start."""
        cutter.wait_for_color(RED)
        window = cutter.window
        window.showMinimized()
        cutter.app.controller.handle_forwarded([str(cutter.clip)])
        assert cutter.window is window
        assert not window.isMinimized()
        assert not window.playing
        assert window.windowTitle() == "clip.mp4 - VerdiClip"
        assert not cutter.app.controller.editors

    def test_open_dialog_offers_videos(
        self, cutter: Cutter, sample: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-VID-01: tray → Open image or video… takes both."""
        filters: list[str] = []

        def choose(*args: object) -> tuple[str, str]:
            filters.append(str(args[-1]))
            return str(sample), ""

        monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)
        cutter.app.controller.tray.action("open").trigger()
        assert len(cutter.app.controller.videos.windows) == 2
        assert "*.webm" in filters[0]
        assert "*.png" in filters[0]

    def test_dropping_a_video_opens_it(self, cutter: Cutter, sample: Path) -> None:
        """UX-VID-01: a video window takes drops too."""
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(sample))])
        cutter.window.dropEvent(
            QDropEvent(
                QPointF(5, 5),
                Qt.DropAction.CopyAction,
                data,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        paths = {w.path for w in cutter.app.controller.videos.windows}
        assert paths == {cutter.clip, sample}

    def test_a_broken_file_is_explained(
        self, make_app: AppFactory, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """UX-VID-01: no window opens for what can't be played."""
        caplog.set_level(logging.INFO)
        path = tmp_path / "broken.mp4"
        path.write_bytes(b"nonsense")
        app = make_app()
        app.controller.open_image(path)
        assert app.controller.videos.windows == ()
        assert "Could not open video" in caplog.text
        assert "broken.mp4" in caplog.text

    @pytest.mark.parametrize("opens", [True, False])
    def test_a_finished_recording_opens(
        self, qtbot: QtBot, make_app: AppFactory, *, opens: bool
    ) -> None:
        """UX-VID-01, UX-REC-04: unless that is turned off in Settings."""
        app = make_app(recording=FakeDevices())
        settings = app.controller.settings
        app.controller.apply_settings(
            replace(settings, recording=replace(settings.recording, open_editor=opens))
        )
        director = Director(qtbot, app)
        director.choose((100, 100), (300, 250))
        director.click("Record")
        director.wait_for(BarState.RECORDING)
        qtbot.wait(300)
        director.click("Stop")
        path = director.wait_for_file()
        assert [w.path for w in app.controller.videos.windows] == [path] * opens


class TestPlaying:
    """UX-VID-02."""

    def test_space_plays_past_the_cut_and_stops_at_the_end(
        self, cutter: Cutter, speakers: FakeSpeakers, qtbot: QtBot
    ) -> None:
        """UX-VID-02: then it starts over."""
        cutter.timeline.select(Span(0.3, 2.6))
        cutter.press(Qt.Key.Key_Delete)
        cutter.press(Qt.Key.Key_Home)
        cutter.press(Qt.Key.Key_Space)
        assert cutter.window.playing
        assert cutter.button("Pause")
        qtbot.waitUntil(lambda: not cutter.window.playing, timeout=5000)
        cutter.wait_for_color(BLUE)
        assert any(speakers.opened[0].heard)

        cutter.click("Play")
        qtbot.waitUntil(lambda: cutter.window.moment < 0.3, timeout=5000)
        cutter.click("Pause")
        assert not cutter.window.playing

    def test_keys_and_clicks_move_the_playhead(self, cutter: Cutter) -> None:
        """UX-VID-02: by a picture, a second, to either end, or anywhere."""
        window = cutter.window
        cutter.press(Qt.Key.Key_Right)
        assert window.moment == pytest.approx(0.05, abs=0.01)
        cutter.press(Qt.Key.Key_Right, SHIFT)
        cutter.press(Qt.Key.Key_Left)
        assert window.moment == pytest.approx(1, abs=0.01)
        cutter.press(Qt.Key.Key_Left, SHIFT)
        cutter.press(Qt.Key.Key_Left, SHIFT)
        assert window.moment == 0
        cutter.press(Qt.Key.Key_End)
        cutter.wait_for_color(BLUE)
        cutter.press(Qt.Key.Key_Home)
        cutter.wait_for_color(RED)
        QTest.mouseClick(cutter.timeline, Qt.MouseButton.LeftButton, pos=cutter.at(1.5))
        cutter.wait_for_color(GREEN)
        assert cutter.timeline.selection is None


def test_icons_follow_the_theme(cutter: Cutter) -> None:
    """UX-VID-02: the controls stay readable in light and dark."""
    button = cutter.button("Play")

    def ink() -> QImage:
        return button.icon().pixmap(20, 20).toImage()

    try:
        ThemeManager.apply(Theme.LIGHT)
        light = ink()
        ThemeManager.apply(Theme.DARK)
        dark = ink()
    finally:
        ThemeManager.apply(Theme.SYSTEM)
    assert dark != light


class TestEditing:
    """UX-VID-03 to UX-VID-06."""

    def test_drag_selects_and_edges_adjust(self, cutter: Cutter) -> None:
        """UX-VID-03: a click elsewhere or Esc selects nothing."""
        cutter.drag(2, 1)
        assert cutter.timeline.selection is not None
        assert cutter.timeline.selection.start == pytest.approx(1, abs=0.02)
        cutter.drag(1, 0.5)
        chosen = cutter.timeline.selection
        assert chosen is not None
        assert (chosen.start, chosen.end) == pytest.approx((0.5, 2), abs=0.02)

        left = Qt.MouseButton.LeftButton
        QTest.mouseClick(cutter.timeline, left, pos=cutter.at(1.2))
        assert cutter.timeline.selection == chosen
        QTest.mouseClick(cutter.timeline, left, pos=cutter.at(2.7))
        assert cutter.timeline.selection is None

        cutter.press(Qt.Key.Key_A, CTRL)
        assert cutter.timeline.selection is not None
        assert not cutter.button("Cut out the selection").isEnabled()
        cutter.press(Qt.Key.Key_Escape)
        assert cutter.timeline.selection is None

    def test_i_and_o_select_around_the_playhead(self, cutter: Cutter) -> None:
        """UX-VID-03: the picture on screen at O is part of the selection."""
        cutter.window.go_to(1)
        cutter.press(Qt.Key.Key_I)
        cutter.window.go_to(2)
        cutter.press(Qt.Key.Key_O)
        chosen = cutter.timeline.selection
        assert chosen is not None
        assert (chosen.start, chosen.end) == pytest.approx((1, 2.05), abs=0.01)

        cutter.window.go_to(0.5)
        cutter.press(Qt.Key.Key_O)  # Before the start: select from the beginning
        assert cutter.timeline.selection is not None
        assert cutter.timeline.selection.start == 0
        cutter.window.go_to(2.5)
        cutter.press(Qt.Key.Key_I)  # After the end: select to the end
        assert cutter.timeline.selection.start == 2.5

    def test_trim_cut_put_back_undo_redo(self, cutter: Cutter) -> None:
        """UX-VID-04, UX-VID-06: buttons are on only when they'd do something."""
        window = cutter.window
        for name in (
            "Keep only the selection",
            "Cut out the selection",
            "Put back what was cut from the selection",
            "Undo",
            "Redo",
        ):
            assert not cutter.button(name).isEnabled()

        cutter.drag(0.5, 2.5)
        assert not cutter.button("Put back what was cut from the selection").isEnabled()
        cutter.press(Qt.Key.Key_T, CTRL)
        assert window.edits.length == pytest.approx(2, abs=0.03)
        assert window.windowTitle().startswith("clip.mp4*")
        cutter.drag(1, 2)
        cutter.press(Qt.Key.Key_Delete)
        assert window.edits.length == pytest.approx(1, abs=0.04)
        assert cutter.timeline.selection is None

        QTest.mouseDClick(
            cutter.timeline, Qt.MouseButton.LeftButton, pos=cutter.at(1.5)
        )
        cutter.press(Qt.Key.Key_B, CTRL)
        assert window.edits.length == pytest.approx(2, abs=0.04)
        for _ in range(3):
            cutter.press(Qt.Key.Key_Z, CTRL)
        assert not window.unsaved
        assert not cutter.button("Undo").isEnabled()
        cutter.press(Qt.Key.Key_Y, CTRL)
        cutter.click("Redo")
        assert window.edits.length == pytest.approx(1, abs=0.04)

    def test_mute_while_playing(
        self, cutter: Cutter, speakers: FakeSpeakers, qtbot: QtBot
    ) -> None:
        """UX-VID-05: the sound stops at once; the picture goes on."""
        cutter.press(Qt.Key.Key_Space)
        qtbot.waitUntil(lambda: cutter.window.moment > 0.1, timeout=5000)
        cutter.press(Qt.Key.Key_M)
        qtbot.waitUntil(lambda: speakers.opened[0].closed, timeout=5000)
        assert cutter.window.playing
        assert cutter.button("Put the sound back")
        cutter.press(Qt.Key.Key_M)
        assert not cutter.window.edits.muted


class TestSaving:
    """UX-VID-07 and UX-VID-08."""

    def test_saves_only_what_is_kept(self, cutter: Cutter, tmp_path: Path) -> None:
        """UX-VID-07: a name without a type gets the chosen one."""
        before = cutter.clip.read_bytes()
        cutter.timeline.select(Span(1, 3))
        cutter.press(Qt.Key.Key_Delete)
        cutter.save(tmp_path / "short")

        saved = Video.read(tmp_path / "short.mp4")
        assert near(saved.color, RED)
        assert saved.sound_seconds == pytest.approx(1, abs=0.1)
        assert cutter.clip.read_bytes() == before
        assert "short.mp4" in cutter.window.message
        assert not cutter.window.unsaved
        cutter.press(Qt.Key.Key_Z, CTRL)
        assert cutter.window.unsaved

    def test_replacing_the_original_reopens_it(self, cutter: Cutter) -> None:
        """UX-VID-07: picking the same name is the one way to change the file."""
        cutter.timeline.select(Span(0, 2))
        cutter.press(Qt.Key.Key_Delete)
        cutter.save(cutter.clip)
        assert cutter.window.edits.length == pytest.approx(1, abs=0.1)
        assert not cutter.window.unsaved
        cutter.wait_for_color(BLUE)

    def test_cancel_and_close_while_saving(
        self, cutter: Cutter, tmp_path: Path, qtbot: QtBot
    ) -> None:
        """UX-VID-07, UX-VID-08: the window waits; cancelling leaves no file."""
        cutter.name_file(tmp_path / "out.webm")
        cutter.press(Qt.Key.Key_S, CTRL)
        assert cutter.window.saving
        assert not cutter.window.close()
        assert "Still saving" in cutter.window.message
        cutter.click("Cancel")
        qtbot.waitUntil(lambda: not cutter.window.saving, timeout=20_000)
        assert "cancelled" in cutter.window.message
        assert not list(tmp_path.glob("out*"))

    def test_a_failed_save_says_why(self, cutter: Cutter, tmp_path: Path) -> None:
        """UX-VID-07: and keeps the edits."""
        (tmp_path / "file").write_bytes(b"")
        cutter.press(Qt.Key.Key_M)
        cutter.save(tmp_path / "file" / "out.mp4")
        assert "Could not" in cutter.window.message
        assert cutter.window.unsaved

    @pytest.mark.parametrize("choice", list(CloseChoice))
    def test_closing_asks_about_edits(
        self,
        cutter: Cutter,
        tmp_path: Path,
        qtbot: QtBot,
        monkeypatch: pytest.MonkeyPatch,
        choice: CloseChoice,
    ) -> None:
        """UX-VID-08: save closes after the file is complete."""
        monkeypatch.setattr(ClosePrompt, "ask", lambda *_args: choice)
        cutter.press(Qt.Key.Key_M)
        cutter.name_file(tmp_path / "out.mp4")
        videos = cutter.app.controller.videos
        assert videos.close_all() is (choice is CloseChoice.DISCARD)
        if choice is CloseChoice.CANCEL:
            assert cutter.window.unsaved
            cutter.press(Qt.Key.Key_Z, CTRL)
            assert cutter.window.close()
        qtbot.waitUntil(lambda: videos.windows == (), timeout=20_000)
        assert (tmp_path / "out.mp4").exists() is (choice is CloseChoice.SAVE)


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "0:00.0"), (7.3, "0:07.3"), (754, "12:34.0"), (3723.95, "1:02:03.9")],
)
def test_times_read_like_a_clock(seconds: float, text: str) -> None:
    """UX-VID-02: with tenths, as cuts need them."""
    assert precise_time(seconds) == text
