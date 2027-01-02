"""Record an area of the screen, with sound, on background threads."""

from __future__ import annotations

import logging
import queue
import threading
import time
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Final

import av
from PySide6.QtCore import QObject, Signal

from verdiclip.exceptions import AppError, RecordingError
from verdiclip.recording.clock import RecordingClock
from verdiclip.recording.encoder import VideoEncoder
from verdiclip.recording.mixer import AudioMixer
from verdiclip.recording.models import (
    RecordingDevices,
    RecordingPlan,
    RecordingResult,
    ScreenGrabber,
    SoundStream,
)

logger = logging.getLogger(__name__)

# Pictures waiting to be encoded; past this they are skipped, not piled up
_WAITING_PICTURES: Final = 4
# How far sound is written behind the picture, so late packets still fit in
_SOUND_DELAY: Final = 0.3
_PAUSED_POLL: Final = 0.02
# While Windows shows no screen, the last picture is written again this often,
# so the sound that goes with it doesn't pile up in memory
_HOLD: Final = 0.5


@dataclass(frozen=True, slots=True)
class _Picture:
    frame: av.VideoFrame
    seconds: float


@dataclass(slots=True)
class _Session:
    """What one running recording holds open."""

    screen: ScreenGrabber
    sounds: list[SoundStream]
    encoder: VideoEncoder
    mixer: AudioMixer


class Recorder(QObject):
    """Makes one recording, once.

    One thread copies the screen and collects sound; another encodes, so slow
    encoding costs pictures instead of sound. Signals arrive on the thread that
    owns this object.
    """

    started = Signal()
    failed = Signal(str)  # Nothing was recorded, and why
    finished = Signal(object)  # RecordingResult

    def __init__(self, plan: RecordingPlan, devices: RecordingDevices) -> None:
        super().__init__()
        self._plan = plan
        self._devices = devices
        self._clock = RecordingClock()
        self._size = (int(plan.area.width), int(plan.area.height))
        self._stop = threading.Event()
        self._pictures: queue.Queue[_Picture | None] = queue.Queue(_WAITING_PICTURES)
        self._problem = ""
        self._thread = threading.Thread(
            target=self._run, name="screen-recording", daemon=True
        )

    @property
    def elapsed(self) -> float:
        """Return the seconds recorded so far, without pauses."""
        return self._clock.elapsed

    @property
    def paused(self) -> bool:
        """Return whether recording is paused (or not started)."""
        return not self._clock.running

    def start(self) -> None:
        """Open the devices and record; ``started`` or ``failed`` follows."""
        self._thread.start()

    def pause(self) -> None:
        """Leave out what happens from now on."""
        self._clock.pause()

    def resume(self) -> None:
        """Go on recording after ``pause``."""
        if not self._stop.is_set():
            self._clock.start()

    def stop(self) -> None:
        """End the recording; ``finished`` follows once the file is complete."""
        self._clock.pause()
        self._stop.set()

    def wait(self, seconds: float) -> bool:
        """Block until the file is complete; return whether it is."""
        if self._thread.is_alive():
            self._thread.join(seconds)
        return not self._thread.is_alive()

    # On the recording thread

    def _run(self) -> None:
        began = False
        try:
            with self._devices.on_this_thread(), ExitStack[None]() as cleanup:
                session = self._open(cleanup)
                began = True
                self._record(session)
        except AppError as err:
            logger.warning("Recording failed: %s", err)
            self._problem = self._problem or str(err)
        except Exception as err:
            logger.exception("Recording failed")
            self._problem = self._problem or f"Unexpected error: {err}"
        if not began:
            self._plan.path.unlink(missing_ok=True)
            self.failed.emit(self._problem)
            return
        self.finished.emit(
            RecordingResult(self._plan.path, self._clock.elapsed, self._problem)
        )

    def _open(self, cleanup: ExitStack[None]) -> _Session:
        """Open everything before the first picture, so nothing is half recorded."""
        plan = self._plan
        screen = self._devices.open_screen(
            plan.area,
            VideoEncoder.row_pixels(self._size),
            show_pointer=plan.show_pointer,
        )
        cleanup.callback(screen.close)
        if screen.grab() is None:
            msg = "Windows doesn't let VerdiClip see the screen right now"
            raise RecordingError(msg)
        sounds: list[SoundStream] = []
        for source in plan.sounds:
            stream = self._devices.open_sound(source)
            cleanup.callback(stream.close)
            sounds.append(stream)
        encoder = VideoEncoder(
            plan.path,
            plan.video_format,
            self._size,
            plan.frames_per_second,
            sound=bool(sounds),
        )
        return _Session(screen, sounds, encoder, AudioMixer(len(sounds)))

    def _record(self, session: _Session) -> None:
        encoding = threading.Thread(
            target=self._encode, args=(session,), name="screen-encoding", daemon=True
        )
        encoding.start()
        try:
            self._clock.start()
            self.started.emit()
            interval = 1 / self._plan.frames_per_second
            due = time.perf_counter()
            while not self._stop.is_set():
                self._collect_sound(session)
                if self._clock.running:
                    self._take_picture(session.screen)
                    # Skip missed turns instead of rushing to catch up
                    due = max(due + interval, time.perf_counter() - interval)
                else:
                    due = time.perf_counter() + _PAUSED_POLL
                self._stop.wait(max(0.0, due - time.perf_counter()))
            self._collect_sound(session)
        finally:
            self._clock.pause()
            self._pictures.put(None)
            encoding.join()

    def _take_picture(self, screen: ScreenGrabber) -> None:
        pixels = screen.grab()
        seconds = self._clock.at(time.perf_counter())
        # No pixels: locked, or asking for an administrator. The last picture
        # stays until the desktop is back.
        if pixels is None or seconds is None or self._pictures.full():
            return
        self._pictures.put(_Picture(VideoEncoder.picture(self._size, pixels), seconds))

    def _collect_sound(self, session: _Session) -> None:
        for index, stream in enumerate(session.sounds):
            for heard in stream.read():
                seconds = self._clock.at(heard.moment)
                if seconds is not None:
                    session.mixer.add(index, seconds, heard.samples)

    # On the encoding thread

    def _encode(self, session: _Session) -> None:
        """Write pictures and sound until the end; after an error, only drain."""
        last: _Picture | None = None
        broken = False
        while (picture := self._next_picture(last)) is not None:
            if broken:
                continue
            try:
                session.encoder.write_picture(picture.frame, picture.seconds)
                session.encoder.write_sound(
                    session.mixer.take_until(picture.seconds - _SOUND_DELAY)
                )
                last = picture
            except AppError as err:
                broken = True
                self._give_up(err)
        try:
            if not broken and last is not None:
                end = self._clock.elapsed
                # Hold the last picture to the end, or the video stops early
                session.encoder.write_picture(last.frame, end)
                session.encoder.write_sound(session.mixer.take_until(end))
            session.encoder.close()
        except AppError as err:
            self._give_up(err)

    def _next_picture(self, last: _Picture | None) -> _Picture | None:
        """Wait for a picture, or hold ``last``; None at the end."""
        while True:
            try:
                return self._pictures.get(timeout=_HOLD)
            except queue.Empty:
                now = self._clock.elapsed
                if last is not None and now > last.seconds:  # Not paused
                    return _Picture(last.frame, now)

    def _give_up(self, err: AppError) -> None:
        """Stop because the file can't be written, such as on a full disk."""
        logger.warning("Recording stopped: %s", err)
        self._problem = self._problem or str(err)
        self._stop.set()
