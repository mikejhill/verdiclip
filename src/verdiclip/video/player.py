"""Show a video's pictures and play its sound, edits included."""

from __future__ import annotations

import logging
import threading
import time
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Final, Protocol

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QImage

from verdiclip.exceptions import AppError
from verdiclip.platform.sound import SAMPLE_RATE, Speaker
from verdiclip.video.edits import Edits, Span
from verdiclip.video.media import EditedSound, Picture, PictureReader, edited_pictures

logger = logging.getLogger(__name__)

_POLL: Final = 0.01  # Seconds between checks on sound and commands
# A picture this late is skipped, so a slow PC stays in step with the sound
_LATE: Final = 0.1
_LONGEST_SKIP: Final = 0.25


class PlaybackDevices(Protocol):
    """Opens what a video's sound is played on."""

    def on_this_thread(self) -> AbstractContextManager[object]:
        """Prepare the calling thread to open and use devices."""

    def open_speaker(self) -> Speaker:
        """Return the speakers.

        Raises:
            AppError: If there are none.
        """


class _Clock:
    """Says how much was played. Sound sets the pace, if there is any."""

    def __init__(self, sound: EditedSound | None, speaker: Speaker | None) -> None:
        self._sound, self._speaker = sound, speaker
        self._started = time.perf_counter()

    def now(self) -> float:
        """Keep the sound going and return the seconds played."""
        if self._sound is None or self._speaker is None:
            return time.perf_counter() - self._started
        try:
            self._speaker.write(self._sound.take(self._speaker.room()))
            seconds = self._speaker.played() / SAMPLE_RATE
        except (OSError, AppError) as err:  # Unplugged: go on without sound
            logger.info("Playing on without sound: %s", err)
            self.close()
            return time.perf_counter() - self._started
        self._started = time.perf_counter() - seconds
        return seconds

    def close(self) -> None:
        """Stop the sound."""
        if self._speaker is not None:
            self._speaker.close()
        if self._sound is not None:
            self._sound.close()
        self._sound = self._speaker = None


class Player(QObject):
    """Plays one file on a thread of its own.

    Methods return at once. ``pictured`` says that ``picture`` and ``moment``
    are new; if the window is slower than the video, it gets only the latest.
    """

    pictured = Signal()
    ended = Signal()  # Played to the end of the edited video
    failed = Signal(str)
    _ready = Signal()

    def __init__(
        self, path: Path, devices: PlaybackDevices | None, *, has_sound: bool
    ) -> None:
        super().__init__()
        self._path, self._devices = path, devices
        self._has_sound = has_sound
        self._changed = threading.Condition()
        # All below is guarded by _changed
        self._request = 0  # Goes up with every command
        self._seek: float | None = None
        self._edits: Edits | None = None  # Set while playing
        self._from = 0.0
        self._size = QSize()
        self._closing = False
        self._latest: tuple[QImage, float] | None = None
        self._announced = False

        self._shown: tuple[QImage, float] = QImage(), 0.0
        self._playing = False
        self._ready.connect(self._take_picture, Qt.ConnectionType.QueuedConnection)
        self.ended.connect(self._on_ended, Qt.ConnectionType.QueuedConnection)
        self._thread = threading.Thread(
            target=self._run, name="video-player", daemon=True
        )

    # On the window's thread

    @property
    def picture(self) -> QImage:
        """Return the picture to show."""
        return self._shown[0]

    @property
    def moment(self) -> float:
        """Return when ``picture`` appears in the original video."""
        return self._shown[1]

    @property
    def playing(self) -> bool:
        """Return whether the video is running."""
        return self._playing

    def resize(self, size: QSize) -> None:
        """Make pictures of ``size`` from now on."""
        with self._changed:
            if size == self._size:
                return
            self._size = size
        if not self._playing:
            self.seek(self._from)

    def seek(self, moment: float) -> None:
        """Stop, and show the picture at ``moment`` of the original."""
        self._playing = False
        self._command(moment, None)

    def play(self, edits: Edits, moment: float) -> None:
        """Play ``edits`` from ``moment`` of the original on."""
        self._playing = True
        self._command(moment, edits)

    def _command(self, moment: float, edits: Edits | None) -> None:
        if self._thread.ident is None:  # Only now is everyone listening
            self._thread.start()
        with self._changed:
            self._request += 1
            self._from = moment
            self._seek = moment if edits is None else None
            self._edits = edits
            self._changed.notify_all()

    def close(self) -> None:
        """Stop and let go of the file."""
        self._playing = False
        with self._changed:
            self._closing = True
            self._request += 1
            self._changed.notify_all()
        if self._thread.ident is not None:
            self._thread.join()

    def _take_picture(self) -> None:
        with self._changed:
            self._announced = False
            latest = self._latest
        if latest is not None:
            self._shown = latest
            self.pictured.emit()

    def _on_ended(self) -> None:
        with self._changed:
            if self._edits is None:  # Played again, or sought, in the meantime
                self._playing = False

    # On the player's thread

    def _run(self) -> None:
        try:
            devices = self._devices
            with devices.on_this_thread() if devices else nullcontext():
                reader = PictureReader(self._path)
                try:
                    self._serve(reader)
                finally:
                    reader.close()
        except AppError as err:
            self.failed.emit(str(err))
        except Exception as err:
            logger.exception("The video player failed")
            self.failed.emit(f"Could not play the video: {err}")

    def _serve(self, reader: PictureReader) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(
                    lambda: (
                        self._closing
                        or self._seek is not None
                        or self._edits is not None
                    )
                )
                if self._closing:
                    return
                request = self._request
                seek, self._seek = self._seek, None
                edits, moment = self._edits, self._from
            if edits is not None:
                self._play(reader, edits, moment, request)
            elif seek is not None:
                picture = reader.at(seek)
                if picture is not None:
                    self._show(Picture(seek, picture.frame), request)

    def _play(
        self, reader: PictureReader, edits: Edits, moment: float, request: int
    ) -> None:
        spans = edits.kept_from(moment) or edits.kept
        clock = self._start_clock(edits, spans)
        try:
            last_shown = 0.0
            for shown in edited_pictures(reader, spans):
                now = self._wait_until(clock, shown.seconds, request)
                if now is None:
                    return
                if now - shown.seconds > _LATE and now - last_shown < _LONGEST_SKIP:
                    continue
                last_shown = now
                self._show(Picture(shown.moment, shown.frame), request)
            length = sum(span.length for span in spans)
            if self._wait_until(clock, length, request) is None:
                return
        finally:
            clock.close()
        with self._changed:
            if self._request != request:
                return
            self._edits = None
            self._from = spans[-1].end
        self.ended.emit()

    def _start_clock(self, edits: Edits, spans: tuple[Span, ...]) -> _Clock:
        if edits.muted or not self._has_sound or self._devices is None:
            return _Clock(None, None)
        try:
            speaker = self._devices.open_speaker()
        except AppError as err:
            logger.info("Playing without sound: %s", err)
            return _Clock(None, None)
        try:
            return _Clock(EditedSound(self._path, spans), speaker)
        except AppError:
            speaker.close()
            raise

    def _wait_until(self, clock: _Clock, due: float, request: int) -> float | None:
        """Return the time once ``due`` has come; None if there is a new command."""
        while True:
            now = clock.now()
            with self._changed:
                if self._request != request:
                    return None
                if now >= due:
                    return now
                self._changed.wait(min(due - now, _POLL))

    def _show(self, picture: Picture, request: int) -> None:
        """Hand ``picture`` to the window, scaled to what it asked for."""
        with self._changed:
            size = self._size
        if size.isEmpty():
            size = QSize(picture.frame.width, picture.frame.height)
        small = picture.frame.reformat(size.width(), size.height(), "bgra")
        plane = small.planes[0]
        image = QImage(
            bytes(plane),
            small.width,
            small.height,
            plane.line_size,
            QImage.Format.Format_RGB32,
        ).copy()
        with self._changed:
            if self._request != request:
                return
            self._latest = image, picture.moment
            announce, self._announced = not self._announced, True
        if announce:
            self._ready.emit()
