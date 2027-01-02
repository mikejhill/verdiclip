"""Recording journeys: choose an area, record it with sound, get a video file."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton
from pytestqt.qtbot import QtBot
from tests.recording.fakes import FakeDevices, Video
from tests.ux.test_app_journeys import App, AppFactory
from tests.ux.test_app_journeys import make_app as _make_app
from tests.ux.test_capture_journeys import Overlay

from verdiclip.capture.models import ScreenGeometry
from verdiclip.geometry import Rect
from verdiclip.recording import session as session_module
from verdiclip.recording.bar import BarState, RecordingBar, beside, clock_text
from verdiclip.recording.models import SoundSource
from verdiclip.recording.session import RecordingSession
from verdiclip.settings import RecordingSettings, Settings, SettingsError, VideoFormat

pytestmark = pytest.mark.ux
make_app = _make_app


class Director:
    """Records the way a person would."""

    def __init__(self, qtbot: QtBot, app: App) -> None:
        self._qtbot = qtbot
        self.app = app

    @property
    def session(self) -> RecordingSession:
        """Return the app's recording service."""
        session = self.app.controller.recording
        assert session is not None
        return session

    @property
    def bar(self) -> RecordingBar:
        """Return the controls on screen."""
        bar = self.session.bar
        assert bar is not None
        return bar

    def press_hotkey(self) -> Overlay:
        """Press the hotkey and return the chooser it opens."""
        # Let a bar that just closed give up the focus, as a person's pace does
        self._qtbot.wait(20)
        self.app.press_hotkey("recording")
        return Overlay(self.app.controller.capture)

    def choose(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        """Press the hotkey and drag an area."""
        self.press_hotkey().drag(start, end)

    def click(self, name: str) -> None:
        """Click the bar's button called ``name``."""
        QTest.mouseClick(self.button(name), Qt.MouseButton.LeftButton)

    def button(self, name: str) -> QPushButton:
        """Return the visible button called ``name``."""
        return next(
            b
            for b in self.bar.findChildren(QPushButton)
            if name in {b.text(), b.accessibleName()} and b.isVisible()
        )

    def texts(self) -> list[str]:
        """Return everything the bar says."""
        labels = [w.text() for w in self.bar.findChildren(QLabel) if w.isVisible()]
        buttons = self.bar.findChildren(QPushButton)
        return labels + [b.text() for b in buttons if b.isVisible()]

    def wait_for(self, state: BarState) -> None:
        """Wait until the bar shows ``state``."""
        self._qtbot.waitUntil(lambda: self.bar.state is state, timeout=10_000)

    def wait_for_file(self) -> Path:
        """Wait until the recording is saved; return its only file."""
        self._qtbot.waitUntil(lambda: not self.session.active, timeout=10_000)
        folder = self.app.controller.settings.recording.directory
        (path,) = folder.iterdir()
        return path


@pytest.fixture
def devices() -> FakeDevices:
    """Return pretend screen and sound devices."""
    return FakeDevices()


@pytest.fixture
def director(
    qtbot: QtBot, make_app: AppFactory, devices: FakeDevices
) -> Iterator[Director]:
    """Return someone recording with a running app."""
    yield Director(qtbot, make_app(recording=devices))
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, RecordingBar):
            widget.hide()


class TestChoosing:
    """Before anything is recorded."""

    def test_hotkey_chooses_an_area_then_offers_to_record(
        self, director: Director, devices: FakeDevices
    ) -> None:
        """UX-REC-01: nothing is captured or recorded until Record is pressed."""
        director.choose((100, 100), (300, 250))

        assert director.bar.isVisible()
        assert {"Record", "System audio", "Microphone"} <= set(director.texts())
        (outline,) = director.session.outlines
        assert outline.isVisible()
        assert not outline.mask().contains(QPoint(100, 80))  # Hollow
        assert not director.app.controller.editors
        assert devices.areas == []
        # Repeat still repeats the last capture, and there was none
        director.app.press_hotkey("repeat")
        assert director.app.controller.capture.is_selecting

    def test_escape_cancels(self, director: Director) -> None:
        """UX-REC-01: Esc on the bar leaves nothing behind."""
        director.choose((100, 100), (300, 250))
        QTest.keyClick(director.bar, Qt.Key.Key_Escape)

        assert director.session.bar is None
        assert not director.session.active
        assert not director.app.controller.settings.recording.directory.exists()

    def test_the_close_button_and_alt_f4_cancel(self, director: Director) -> None:
        """UX-REC-01: the bar's other ways out."""
        director.choose((100, 100), (300, 250))
        director.click("Cancel")
        assert not director.session.active

        director.choose((100, 100), (300, 250))
        director.bar.close()
        assert not director.session.active

    def test_clicking_a_window_records_its_area_under_its_name(
        self, director: Director, devices: FakeDevices
    ) -> None:
        """UX-REC-01: modifiers that change a capture change nothing here."""
        director.press_hotkey().click(
            (150, 100), modifier=Qt.KeyboardModifier.ControlModifier
        )
        QTest.keyClick(director.bar, Qt.Key.Key_Return)
        director.wait_for(BarState.RECORDING)
        director.click("Stop")

        assert "Notepad" in director.wait_for_file().name
        assert devices.areas == [Rect(10, 10, 300, 200)]

    def test_a_tiny_area_is_refused(
        self, director: Director, caplog: pytest.LogCaptureFixture
    ) -> None:
        """UX-REC-01: the reason is shown."""
        director.choose((100, 100), (110, 110))

        assert not director.session.active
        assert "too small to record" in caplog.text

    def test_choosing_sound_is_remembered(self, director: Director) -> None:
        """UX-REC-02: the next recording starts with the same sound."""
        director.choose((100, 100), (300, 250))
        director.click("System audio")
        director.click("Microphone")
        QTest.keyClick(director.bar, Qt.Key.Key_Escape)

        stored = director.app.store.load().recording
        assert (stored.system_audio, stored.microphone) == (False, True)
        director.choose((100, 100), (300, 250))
        assert not director.button("System audio").isChecked()
        assert director.button("Microphone").isChecked()
        assert director.button("Microphone").toolTip() == "Records the microphone"

    def test_sound_is_used_even_if_it_cannot_be_remembered(
        self, director: Director, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-REC-02: an unwritable settings file doesn't get in the way."""

        def refuse(_settings: Settings) -> None:
            raise SettingsError("read-only")

        monkeypatch.setattr(director.app.store, "save", refuse)
        director.choose((100, 100), (300, 250))
        director.click("Microphone")
        assert director.app.controller.settings.recording.microphone


class TestRecording:
    """While recording, and the file after it."""

    def test_record_pause_resume_and_stop(
        self, director: Director, devices: FakeDevices, qtbot: QtBot
    ) -> None:
        """UX-REC-03, UX-REC-04: the file holds the area, sound, and no pause."""
        director.choose((100, 100), (300, 251))
        director.click("Microphone")
        director.click("Record")
        director.wait_for(BarState.RECORDING)
        qtbot.waitUntil(lambda: "0:01" in director.texts(), timeout=5000)
        director.click("Pause")
        assert "Resume" in director.texts()
        qtbot.wait(1000)
        director.click("Resume")
        assert "Pause" in director.texts()
        director.click("Stop")

        path = director.wait_for_file()
        video = Video.read(path)
        assert path.suffix == ".mp4"
        assert "Recording" in path.name
        assert video.size == (200, 152)  # Both end pixels count; sides are even
        assert 0.9 < video.times[-1] < 1.9
        assert video.loudness > 5000
        assert set(devices.sounds) == {SoundSource.SYSTEM, SoundSource.MICROPHONE}
        assert director.session.outlines == ()

    def test_hotkey_starts_and_stops(self, director: Director) -> None:
        """UX-REC-05: one key does it all, and the tray says what is going on."""
        tray = director.app.controller.tray
        assert tray.action("recording").text().startswith("Record screen")
        director.choose((100, 100), (300, 250))
        director.app.press_hotkey("recording")
        director.wait_for(BarState.RECORDING)
        assert tray.action("recording").text().startswith("Stop recording")
        assert tray.toolTip().startswith("Recording")
        director.app.press_hotkey("recording")

        director.wait_for_file()
        assert tray.action("recording").text().startswith("Record screen")
        assert "click to capture" in tray.toolTip()

    def test_tray_records_too(self, director: Director) -> None:
        """UX-REC-05: without a hotkey, the tray menu chooses, starts, and stops."""
        record = director.app.controller.tray
        record.action("recording").trigger()
        Overlay(director.app.controller.capture).drag((100, 100), (300, 250))
        director.click("Record")
        director.wait_for(BarState.RECORDING)
        record.action("recording").trigger()
        director.wait_for_file()

    def test_notification_opens_the_folder(
        self,
        director: Director,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """UX-REC-04: the notification names the file; a click shows its folder."""
        caplog.set_level(logging.INFO)
        opened: list[QUrl] = []
        monkeypatch.setattr(
            QDesktopServices, "openUrl", lambda url: opened.append(url) or True
        )
        director.choose((100, 100), (300, 250))
        director.click("Record")
        director.wait_for(BarState.RECORDING)
        director.click("Stop")
        path = director.wait_for_file()

        assert "Recording saved" in caplog.text
        assert str(path) in caplog.text
        director.app.controller.tray.messageClicked.emit()
        assert opened == [QUrl.fromLocalFile(str(path.parent))]

    def test_escape_never_ends_a_recording(
        self, director: Director, qtbot: QtBot
    ) -> None:
        """UX-REC-03: Esc is for the recorded app; Enter presses the focused button."""
        director.choose((100, 100), (300, 250))
        director.click("Record")
        director.wait_for(BarState.RECORDING)
        QTest.keyClick(director.bar, Qt.Key.Key_Escape)
        QTest.keyClick(director.bar, Qt.Key.Key_A)
        qtbot.wait(50)
        assert director.bar.state is BarState.RECORDING

        director.button("Stop").setFocus()
        QTest.keyClick(director.button("Stop"), Qt.Key.Key_Return)
        director.wait_for_file()

    def test_closing_the_bar_keeps_the_recording(self, director: Director) -> None:
        """UX-REC-03: Alt+F4 stops and saves rather than discarding."""
        director.choose((100, 100), (300, 250))
        director.click("Record")
        director.wait_for(BarState.RECORDING)
        director.bar.close()
        assert director.wait_for_file().exists()

    def test_controls_never_show_in_the_video(self, director: Director) -> None:
        """UX-REC-03: if Windows can't hide the bar, it goes away instead.

        Windows before 10 version 2004, like this test platform, can't.
        """
        director.press_hotkey().click((700, 500))  # Whole monitor
        assert director.session.outlines == ()
        director.click("Record")
        director.wait_for(BarState.RECORDING)

        assert not director.bar.isVisible()
        director.app.press_hotkey("recording")
        director.wait_for_file()

    def test_quitting_finishes_the_file(self, director: Director, qtbot: QtBot) -> None:
        """UX-REC-07: Exit while recording keeps what was recorded."""
        director.choose((100, 100), (300, 250))
        director.click("Record")
        director.wait_for(BarState.RECORDING)
        qtbot.wait(300)
        director.app.controller.shutdown()

        assert Video.read(director.wait_for_file()).times
        director.app.controller.record_screen()
        assert not director.app.controller.capture.is_selecting

    def test_updates_wait_for_the_recording(self, director: Director) -> None:
        """UX-TRY-12: an automatic update never interrupts a recording."""
        director.choose((100, 100), (300, 250))
        assert director.app.controller._defer_automatic_install()
        QTest.keyClick(director.bar, Qt.Key.Key_Escape)


class TestProblems:
    """What can go wrong, and what the user is told."""

    def test_a_missing_microphone_is_explained_before_recording(
        self, director: Director, devices: FakeDevices, qtbot: QtBot
    ) -> None:
        """UX-REC-06: no silent recording; turn it off or fix it, then go on."""
        devices.missing[SoundSource.MICROPHONE] = "There is no microphone"
        director.choose((100, 100), (300, 250))
        director.click("Microphone")
        director.click("Record")
        qtbot.waitUntil(lambda: "There is no microphone" in director.texts())
        assert director.bar.state is BarState.READY

        director.click("Microphone")
        assert "There is no microphone" not in director.texts()
        director.click("Record")
        director.wait_for(BarState.RECORDING)
        director.click("Stop")
        assert director.wait_for_file().exists()

    def test_blocked_video_library_is_explained(
        self, director: Director, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-REC-06: a policy that blocks FFmpeg stops recording, not VerdiClip."""

        def blocked(*_args: object) -> None:
            raise ImportError("DLL load failed: blocked by group policy")

        monkeypatch.setattr(director.session, "_recorder_factory", blocked)
        director.choose((100, 100), (300, 250))
        director.click("Record")

        assert any("blocked by group policy" in text for text in director.texts())
        assert director.bar.state is BarState.READY

    def test_an_early_end_says_why(
        self, director: Director, devices: FakeDevices, caplog: pytest.LogCaptureFixture
    ) -> None:
        """UX-REC-07: what was recorded is kept, with a warning."""
        director.choose((100, 100), (300, 250))
        director.click("Record")
        director.wait_for(BarState.RECORDING)
        devices.broken_screen = True

        assert director.wait_for_file().exists()
        assert "Recording stopped early" in caplog.text


class TestSettings:
    """Settings → Recording."""

    def test_format_and_folder_apply_to_the_next_recording(
        self, director: Director, tmp_path: Path
    ) -> None:
        """UX-REC-08: no restart needed."""
        controller = director.app.controller
        controller.apply_settings(
            replace(
                controller.settings,
                recording=RecordingSettings(
                    directory=tmp_path / "elsewhere",
                    video_format=VideoFormat.WEBM,
                    frames_per_second=15,
                    system_audio=False,
                ),
            )
        )
        director.choose((100, 100), (300, 250))
        director.click("Record")
        director.wait_for(BarState.RECORDING)
        director.click("Stop")

        path = director.wait_for_file()
        assert path.parent.name == "elsewhere"
        assert Video.read(path).codecs == ("vp9",)


SCREEN = ScreenGeometry("one", Rect(0, 0, 1000, 800), Rect(0, 0, 1500, 1200), 1.5)


class TestPlacement:
    """Where the bar goes."""

    @pytest.mark.parametrize(
        ("area", "top"),
        [
            (Rect(300, 300, 300, 300), 412),  # Below
            (Rect(300, 900, 300, 290), 538),  # Above
            (Rect(0, 0, 1500, 1200), 689),  # Inside
        ],
    )
    def test_out_of_the_way_if_it_can_be(
        self, qtbot: QtBot, area: Rect, top: int
    ) -> None:
        """UX-REC-01: below the area, else above, else inside it."""
        del qtbot
        bar = RecordingBar(system_audio=False, microphone=False)
        size = bar.sizeHint()
        size.setWidth(400)
        size.setHeight(50)
        at = beside(area, SCREEN, size)
        assert at.y() == top
        assert 0 < at.x() < 600

    def test_it_can_be_dragged(self, director: Director) -> None:
        """UX-REC-03: the bar moves off what it covers."""
        director.choose((100, 100), (300, 250))
        bar = director.bar
        before = bar.pos()
        for kind, at in (
            (QEvent.Type.MouseMove, 0),  # Not pressed yet
            (QEvent.Type.MouseButtonPress, 0),
            (QEvent.Type.MouseMove, 40),
            (QEvent.Type.MouseButtonRelease, 40),
            (QEvent.Type.MouseMove, 90),
        ):
            left = Qt.MouseButton.LeftButton
            QApplication.sendEvent(
                bar,
                QMouseEvent(
                    kind,
                    QPointF(2, 2),
                    QPointF(before.x() + 2 + at, before.y() + 2),
                    left,
                    left,
                    Qt.KeyboardModifier.NoModifier,
                ),
            )
        assert bar.pos() == before + QPoint(40, 0)
        QTest.keyClick(bar, Qt.Key.Key_Escape)


@pytest.mark.parametrize(
    ("seconds", "text"), [(7.9, "0:07"), (754, "12:34"), (3723, "1:02:03")]
)
def test_time_reads_like_a_clock(seconds: float, text: str) -> None:
    """UX-REC-03: hours appear only when needed."""
    assert clock_text(seconds) == text


def test_steps_out_of_order_do_nothing(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UX-REC-05: stray clicks and late signals are harmless."""
    del qtbot
    session = RecordingSession(
        RecordingSettings(directory=tmp_path), "{title}", FakeDevices()
    )
    monkeypatch.setattr(session_module, "_make_recorder", None)
    session.start()
    session.stop()
    session.toggle_pause()
    session.cancel()
    session._on_started()
    session._on_sound_changed()
    session.shutdown(0)

    assert not session.active
    session.prepare(Rect(0, 0, 200, 200), "")
    bar = session.bar
    session.prepare(Rect(0, 0, 300, 300), "")
    assert session.bar is bar
    session.cancel()
