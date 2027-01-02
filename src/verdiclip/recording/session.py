"""From a chosen area to a finished recording: the bar, the outline, the recorder."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QObject, QTimer, Signal

from verdiclip.capture.models import ScreenLayout
from verdiclip.geometry import Rect
from verdiclip.output.naming import FilenamePattern
from verdiclip.recording.bar import AreaOutline, BarState, RecordingBar
from verdiclip.recording.models import (
    RecordingDevices,
    RecordingPlan,
    RecordingResult,
    SoundSource,
)
from verdiclip.settings import RecordingSettings

if TYPE_CHECKING:
    from verdiclip.recording.recorder import Recorder

logger = logging.getLogger(__name__)

MIN_SIDE: Final = 32  # Physical pixels
_TICK_MS: Final = 200
DEFAULT_TITLE: Final = "Recording"


@dataclass(frozen=True, slots=True)
class _Target:
    area: Rect
    title: str


def recordable(area: Rect) -> Rect | None:
    """Return ``area`` with even sides, as video needs, or None if too small."""
    width, height = int(area.width) // 2 * 2, int(area.height) // 2 * 2
    if width < MIN_SIDE or height < MIN_SIDE:
        return None
    return Rect(area.x, area.y, width, height)


def _make_recorder(plan: RecordingPlan, devices: RecordingDevices) -> Recorder:
    # Loading FFmpeg takes time and memory that screenshots never need
    from verdiclip.recording.recorder import Recorder  # noqa: PLC0415

    return Recorder(plan, devices)


class RecordingSession(QObject):
    """Runs one recording at a time."""

    saved = Signal(object)  # RecordingResult
    failed = Signal(str)  # The area can't be recorded at all
    state_changed = Signal()
    sound_chosen = Signal(bool, bool)  # System audio, microphone

    def __init__(
        self,
        settings: RecordingSettings,
        filename_pattern: str,
        devices: RecordingDevices,
        *,
        recorder_factory: Callable[
            [RecordingPlan, RecordingDevices], Recorder
        ] = _make_recorder,
    ) -> None:
        super().__init__()
        self._settings = settings
        self._pattern = filename_pattern
        self._devices = devices
        self._recorder_factory = recorder_factory
        self._target: _Target | None = None
        self._bar: RecordingBar | None = None
        self._outlines: list[AreaOutline] = []
        self._recorder: Recorder | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(_TICK_MS)
        self._timer.timeout.connect(self._show_time)

    # State

    @property
    def active(self) -> bool:
        """Return True from choosing an area until its file is complete."""
        return self._target is not None

    @property
    def recording(self) -> bool:
        """Return True while there is a recording to stop."""
        return self._recorder is not None

    @property
    def bar(self) -> RecordingBar | None:
        """Return the controls while they exist."""
        return self._bar

    @property
    def outlines(self) -> tuple[AreaOutline, ...]:
        """Return the frames around the area, one per monitor."""
        return tuple(self._outlines)

    def use(self, settings: RecordingSettings, filename_pattern: str) -> None:
        """Make later recordings with ``settings``."""
        self._settings, self._pattern = settings, filename_pattern

    # Steps

    def prepare(self, area: Rect, title: str) -> None:
        """Offer to record ``area`` (physical pixels)."""
        if self.active:
            return
        fitted = recordable(area)
        if fitted is None:
            self.failed.emit(
                f"The area is too small to record; it must be at least "
                f"{MIN_SIDE} by {MIN_SIDE} pixels."
            )
            return
        self._target = _Target(fitted, title or DEFAULT_TITLE)
        screens = ScreenLayout.current()
        for screen in screens:
            outline = AreaOutline()
            if outline.show_around(fitted, screen):
                self._outlines.append(outline)
            else:
                outline.deleteLater()
        bar = RecordingBar(
            system_audio=self._settings.system_audio,
            microphone=self._settings.microphone,
        )
        bar.record_requested.connect(self.start)
        bar.pause_requested.connect(self.toggle_pause)
        bar.stop_requested.connect(self.stop)
        bar.cancelled.connect(self.cancel)
        bar.sound_changed.connect(self._on_sound_changed)
        self._bar = bar
        bar.open_beside(fitted, screens)
        self.state_changed.emit()

    def advance(self) -> None:
        """Do what the recording hotkey means now: start, or stop."""
        if self._recorder is None:
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        """Record the chosen area."""
        target, bar = self._target, self._bar
        if target is None or bar is None or self._recorder is not None:
            return
        sounds = [
            source
            for source, on in (
                (SoundSource.SYSTEM, bar.system_audio),
                (SoundSource.MICROPHONE, bar.microphone),
            )
            if on
        ]
        video_format = self._settings.video_format
        try:
            plan = RecordingPlan(
                area=target.area,
                path=FilenamePattern(self._pattern).resolve(
                    self._settings.directory,
                    video_format,
                    moment=datetime.now().astimezone(),
                    title=target.title,
                ),
                video_format=video_format,
                frames_per_second=self._settings.frames_per_second,
                sounds=tuple(sounds),
                show_pointer=self._settings.show_pointer,
            )
            recorder = self._recorder_factory(plan, self._devices)
        except (ImportError, OSError, ValueError) as err:
            # A policy can block FFmpeg's libraries; a name pattern can be bad
            logger.exception("Can't record")
            bar.show_message(f"Recording isn't possible: {err}")
            return
        recorder.started.connect(self._on_started)
        recorder.failed.connect(self._on_failed)
        recorder.finished.connect(self._on_finished)
        self._recorder = recorder
        bar.set_state(BarState.STARTING)
        recorder.start()

    def toggle_pause(self) -> None:
        """Pause, or go on recording."""
        recorder, bar = self._recorder, self._bar
        if recorder is None or bar is None:
            return
        if bar.state is BarState.RECORDING:
            recorder.pause()
            bar.set_state(BarState.PAUSED)
        elif bar.state is BarState.PAUSED:
            recorder.resume()
            bar.set_state(BarState.RECORDING)
        self._mark_outlines()
        self.state_changed.emit()

    def stop(self) -> None:
        """End the recording and keep it."""
        if self._recorder is None:
            return
        self._recorder.stop()
        self._timer.stop()
        if self._bar is not None:
            self._show_time()
            self._bar.set_state(BarState.SAVING)
        self._mark_outlines()
        self.state_changed.emit()

    def cancel(self) -> None:
        """Forget the chosen area; a running recording is not affected."""
        if self._recorder is None:
            self._end()

    def shutdown(self, seconds: float) -> None:
        """Finish a running recording before the app closes."""
        recorder = self._recorder
        if recorder is not None:
            recorder.stop()
            if not recorder.wait(seconds):
                logger.warning("The recording was still being saved at exit")
        self._recorder = None
        self._end()

    # Recorder

    def _on_started(self) -> None:
        target, bar = self._target, self._bar
        recorder = self._recorder
        if target is None or bar is None or recorder is None:
            return
        if bar.state is BarState.STARTING:  # Not stopped in the meantime
            bar.set_state(BarState.RECORDING)
        if not bar.may_show_while_recording(target.area, ScreenLayout.current()):
            bar.hide()  # The hotkey and the tray still stop it
        self._mark_outlines()
        self._timer.start()
        self.state_changed.emit()

    def _on_failed(self, message: str) -> None:
        """Let the user change the sound and try again."""
        self._recorder = None
        self._timer.stop()
        if self._bar is not None:
            self._bar.set_state(BarState.READY)
            self._bar.show_message(message)
        self.state_changed.emit()

    def _on_finished(self, result: RecordingResult) -> None:
        self._recorder = None
        self._end()
        self.saved.emit(result)

    def _show_time(self) -> None:
        if self._bar is not None and self._recorder is not None:
            self._bar.show_time(self._recorder.elapsed)

    def _mark_outlines(self) -> None:
        on = self._bar is not None and self._bar.state is BarState.RECORDING
        for outline in self._outlines:
            outline.set_recording(on=on)

    def _on_sound_changed(self) -> None:
        if self._bar is None:
            return
        self._settings = replace(
            self._settings,
            system_audio=self._bar.system_audio,
            microphone=self._bar.microphone,
        )
        self.sound_chosen.emit(self._bar.system_audio, self._bar.microphone)

    def _end(self) -> None:
        self._timer.stop()
        bar, self._bar = self._bar, None
        outlines, self._outlines = self._outlines, []
        for widget in (bar, *outlines):
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        was_active, self._target = self._target is not None, None
        if was_active:
            self.state_changed.emit()
