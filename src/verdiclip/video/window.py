"""The window that plays, edits, and saves a video."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Final, override

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QDragEnterEvent,
    QDropEvent,
    QImage,
    QKeySequence,
    QPainter,
    QPaintEvent,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QStackedLayout,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from verdiclip.design import set_role
from verdiclip.editor.close_prompt import CloseChoice, ClosePrompt
from verdiclip.editor.icons import IconFactory
from verdiclip.exceptions import AppError
from verdiclip.video.edits import Edits, Span
from verdiclip.video.export import Export
from verdiclip.video.media import VideoInfo
from verdiclip.video.player import PlaybackDevices, Player
from verdiclip.video.timeline import Timeline, precise_time

_ICON: Final = 20
_BUTTON: Final = 34
_START_SIZE: Final = QSize(960, 680)
_SMALLEST: Final = QSize(620, 360)
_SAVE_FILTERS: Final = (
    ("mp4", "MP4 video (*.mp4)"),
    ("webm", "WebM video (*.webm)"),
    ("mkv", "Matroska video (*.mkv)"),
    ("gif", "GIF animation, no sound (*.gif)"),
)


class Screen(QWidget):
    """Shows the current picture, as large as fits."""

    resized = Signal()

    def __init__(self, size: tuple[int, int]) -> None:
        super().__init__()
        self._video = QSize(*size)
        self._picture = QImage()
        self.setMinimumSize(160, 90)
        self.setAccessibleName("Video")

    def show_picture(self, picture: QImage) -> None:
        """Show ``picture`` from now on."""
        self._picture = picture
        self.update()

    def fitted(self) -> QRect:
        """Return where the picture goes; small videos aren't blown up."""
        ratio = self.devicePixelRatioF()
        natural = self._video / ratio
        size = (
            natural
            if natural.width() <= self.width() and natural.height() <= self.height()
            else self._video.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        )
        box = QRect(0, 0, max(1, size.width()), max(1, size.height()))
        box.moveCenter(self.rect().center())
        return box

    def pixels(self) -> QSize:
        """Return the size the picture has on the monitor."""
        size = self.fitted().size() * self.devicePixelRatioF()
        return size.boundedTo(self._video).expandedTo(QSize(2, 2))

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Paint the picture on black."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if not self._picture.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(self.fitted(), self._picture)

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        """Ask for pictures of the new size."""
        super().resizeEvent(event)
        self.resized.emit()


class VideoWindow(QWidget):
    """One video: play it, cut it, save the result as a new file."""

    closed = Signal()
    saved = Signal(object)  # Path
    open_requested = Signal(object)  # Path

    def __init__(self, path: Path, devices: PlaybackDevices | None) -> None:
        """Open ``path``.

        Raises:
            VideoError: If it isn't a video that can be played.
        """
        super().__init__()
        self._path, self._devices = path, devices
        self._info = VideoInfo.read(path)
        self._history = [Edits.none(self._info.duration)]
        self._step = 0  # Where undo and redo are in _history
        self._saved_step = 0
        self._export: Export | None = None
        self._export_step = 0
        self._moment = 0.0
        self._player: Player | None = None
        self._closing_after_save = False
        self.setAcceptDrops(True)
        self.setMinimumSize(_SMALLEST)
        self.resize(_START_SIZE)

        self._screen = Screen(self._info.size)
        self._screen.resized.connect(self._fit_pictures)
        self._timeline = Timeline()
        self._timeline.sought.connect(self.go_to)
        self._timeline.selection_changed.connect(self._refresh)
        self._play = self._button("play", self.toggle_play)
        self._time = QLabel()
        self._time.setAccessibleName("Position and length")
        self._keep = self._button("keep_only", self.keep_only_selection)
        self._keep.setToolTip("Keep only the selection (Ctrl+T)")
        self._cut = self._button("cut", self.cut_selection)
        self._cut.setToolTip("Cut out the selection (Delete)")
        self._put_back = self._button("put_back", self.put_back_selection)
        self._put_back.setToolTip("Put back what was cut from the selection (Ctrl+B)")
        self._sound = self._button("speaker", self.toggle_sound)
        self._undo = self._button("undo", self.undo)
        self._undo.setToolTip("Undo (Ctrl+Z)")
        self._redo = self._button("redo", self.redo)
        self._redo.setToolTip("Redo (Ctrl+Y)")
        self._message = QLabel()
        self._message.setWordWrap(True)
        self._save = QPushButton("Save as…")
        self._save.setToolTip("Save the edited video as a new file (Ctrl+S)")
        self._save.clicked.connect(lambda _checked=False: self.save_as())
        self._progress = QProgressBar()
        self._progress.setAccessibleName("Saving")
        self._stop_saving = QPushButton("Cancel")
        self._stop_saving.clicked.connect(lambda _checked=False: self.cancel_save())
        for button in (
            self._keep,
            self._cut,
            self._put_back,
            self._undo,
            self._redo,
        ):
            button.setAccessibleName(button.toolTip().rpartition(" (")[0])
        self._build()
        self._add_shortcuts()
        self._start_player()
        self._refresh()

    def _button(self, icon: str, run: Callable[[], object]) -> QToolButton:
        button = QToolButton()
        button.setProperty("glyph", icon)
        button.setIconSize(QSize(_ICON, _ICON))
        button.setFixedSize(_BUTTON, _BUTTON)
        button.setAutoRaise(True)
        # Space plays and Delete cuts, whatever was clicked last
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        button.clicked.connect(lambda _checked=False: run())
        return button

    def _build(self) -> None:
        tools = QWidget()
        row = QHBoxLayout(tools)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self._play)
        row.addWidget(self._time)
        row.addSpacing(16)
        for button in (self._keep, self._cut, self._put_back, self._sound):
            row.addWidget(button)
        row.addSpacing(16)
        row.addWidget(self._undo)
        row.addWidget(self._redo)
        row.addStretch()
        row.addWidget(self._save)
        saving = QWidget()
        row = QHBoxLayout(saving)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Saving…"))
        row.addWidget(self._progress, 1)
        row.addWidget(self._stop_saving)
        self._bars = QStackedLayout()
        self._bars.addWidget(tools)
        self._bars.addWidget(saving)
        below = QVBoxLayout()
        below.setContentsMargins(12, 4, 12, 12)
        below.addWidget(self._timeline)
        below.addLayout(self._bars)
        below.addWidget(self._message)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self._screen, 1)
        column.addLayout(below)

    def _add_shortcuts(self) -> None:
        keys: tuple[tuple[str, Callable[[], object]], ...] = (
            ("Space", self.toggle_play),
            ("Left", lambda: self._go_by(-self._picture_length)),
            ("Right", lambda: self._go_by(self._picture_length)),
            ("Shift+Left", lambda: self._go_by(-1)),
            ("Shift+Right", lambda: self._go_by(1)),
            ("Home", lambda: self.go_to(0)),
            ("End", lambda: self.go_to(self._info.duration)),
            ("I", self._select_from_here),
            ("O", self._select_to_here),
            ("Ctrl+A", self._select_all),
            ("Esc", lambda: self._timeline.select(None)),
            ("Ctrl+T", self.keep_only_selection),
            ("Delete", self.cut_selection),
            ("Ctrl+B", self.put_back_selection),
            ("M", self.toggle_sound),
            ("Ctrl+Z", self.undo),
            ("Ctrl+Y", self.redo),
            ("Ctrl+Shift+Z", self.redo),
            ("Ctrl+S", self.save_as),
            ("Ctrl+W", self.close),
        )
        for key, run in keys:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda run=run: run())

    # State

    @property
    def path(self) -> Path:
        """Return the video that is open."""
        return self._path

    @property
    def edits(self) -> Edits:
        """Return what was done to the video."""
        return self._history[self._step]

    @property
    def timeline(self) -> Timeline:
        """Return the strip under the video."""
        return self._timeline

    @property
    def screen_view(self) -> Screen:
        """Return the picture's widget."""
        return self._screen

    @property
    def playing(self) -> bool:
        """Return whether the video is running."""
        return self._player is not None and self._player.playing

    @property
    def moment(self) -> float:
        """Return the moment of the original on screen."""
        return self._moment

    @property
    def message(self) -> str:
        """Return what the line under the controls says."""
        return self._message.text()

    @property
    def unsaved(self) -> bool:
        """Return whether closing would lose edits."""
        return self._step != self._saved_step

    @property
    def saving(self) -> bool:
        """Return whether a file is being written."""
        return self._export is not None

    @property
    def _picture_length(self) -> float:
        return 1 / self._info.frames_per_second

    def _refresh(self) -> None:
        """Make every control say what is possible now."""
        edits, selection = self.edits, self._timeline.selection
        self.setWindowTitle(
            f"{self._path.name}{'*' if self.unsaved else ''} - VerdiClip"
        )
        self._timeline.show_edits(edits)
        self._keep.setEnabled(
            selection is not None and edits.keep_only(selection) != edits
        )
        self._cut.setEnabled(selection is not None and edits.cut(selection) != edits)
        self._put_back.setEnabled(
            selection is not None and edits.put_back(selection) != edits
        )
        self._undo.setEnabled(self._step > 0)
        self._redo.setEnabled(self._step < len(self._history) - 1)
        on = self._info.has_sound and not edits.muted
        self._sound.setProperty("glyph", "speaker" if on else "speaker_off")
        self._sound.setEnabled(self._info.has_sound)
        says = (
            "Remove the sound (M)"
            if on
            else "Put the sound back (M)"
            if self._info.has_sound
            else "This video has no sound"
        )
        self._sound.setToolTip(says)
        self._sound.setAccessibleName(says.removesuffix(" (M)"))
        self._show_playing()

    def _show_playing(self) -> None:
        says = "Pause" if self.playing else "Play"
        self._play.setProperty("glyph", says.lower())
        self._play.setToolTip(f"{says} (Space)")
        self._play.setAccessibleName(says)
        icons = IconFactory(self.palette().windowText().color())
        for button in self.findChildren(QToolButton):
            name = button.property("glyph")
            if name:
                button.setIcon(icons.action(str(name)))
        self._show_time()

    def _show_time(self) -> None:
        length = precise_time(self._info.duration)
        if self.edits.length < self._info.duration:
            length += f"  (edited {precise_time(self.edits.length)})"
        self._time.setText(f"{precise_time(self._moment)} / {length}")

    def _say(self, text: str, *, error: bool = False) -> None:
        set_role(self._message, "error" if error else "muted")
        self._message.setText(text)

    # Playing

    def _start_player(self) -> None:
        player = Player(self._path, self._devices, has_sound=self._info.has_sound)
        player.pictured.connect(self._on_pictured)
        player.ended.connect(self._on_ended, Qt.ConnectionType.QueuedConnection)
        player.failed.connect(self._on_player_failed)
        self._player = player
        player.seek(self._moment)
        self._fit_pictures()

    def _stop_player(self) -> None:
        player, self._player = self._player, None
        if player is not None:
            player.close()
            player.deleteLater()

    def _fit_pictures(self) -> None:
        if self._player is not None:
            self._player.resize(self._screen.pixels())

    def _on_pictured(self) -> None:
        if self._player is None:
            return
        self._screen.show_picture(self._player.picture)
        if self._player.playing:
            self._moment = self._player.moment
            self._timeline.show_moment(self._moment)
            self._show_time()

    def _on_ended(self) -> None:
        """Rest at the end, from where Play starts over."""
        if self.playing:
            return
        self._moment = self.edits.kept[-1].end
        self._timeline.show_moment(self._moment)
        self._show_playing()

    def _on_player_failed(self, message: str) -> None:
        self._say(message, error=True)
        self._stop_player()
        self._show_playing()

    def toggle_play(self) -> None:
        """Play from here, or pause."""
        player = self._player
        if player is None:
            return
        if player.playing:
            self.go_to(self._moment)
        else:
            player.play(self.edits, self._moment)
        self._show_playing()

    def go_to(self, moment: float) -> None:
        """Pause at ``moment`` of the original."""
        self._moment = min(max(0.0, moment), self._info.duration)
        self._timeline.show_moment(self._moment)
        if self._player is not None:
            self._player.seek(self._moment)
        self._show_playing()

    def _go_by(self, seconds: float) -> None:
        self.go_to(self._moment + seconds)

    # Selecting

    def _select_from_here(self) -> None:
        chosen = self._timeline.selection
        end = chosen.end if chosen is not None else self._info.duration
        if end <= self._moment:
            end = self._info.duration
        self._timeline.select(Span(self._moment, end))

    def _select_to_here(self) -> None:
        chosen = self._timeline.selection
        start = chosen.start if chosen is not None else 0.0
        if start >= self._moment:
            start = 0.0
        # The picture on screen is part of the selection
        self._timeline.select(Span(start, self._moment + self._picture_length))

    def _select_all(self) -> None:
        self._timeline.select(Span(0.0, self._info.duration))

    # Editing

    def _change(self, edits: Edits) -> None:
        if edits == self.edits or self.saving:
            return
        del self._history[self._step + 1 :]
        if self._saved_step > self._step:
            self._saved_step = -1  # That state can't be reached any more
        self._history.append(edits)
        self._move_to(self._step + 1)

    def _move_to(self, step: int) -> None:
        was_playing = self.playing
        self._step = step
        self._say("")
        if was_playing and self._player is not None:
            self._player.play(self.edits, self._moment)
        self._refresh()

    def keep_only_selection(self) -> None:
        """Leave out everything outside the selection (trim)."""
        selection = self._timeline.selection
        if selection is not None:
            self._change(self.edits.keep_only(selection))
            self._timeline.select(None)

    def cut_selection(self) -> None:
        """Leave out the selection."""
        selection = self._timeline.selection
        if selection is not None:
            self._change(self.edits.cut(selection))
            self._timeline.select(None)

    def put_back_selection(self) -> None:
        """Keep what was cut from the selection after all."""
        selection = self._timeline.selection
        if selection is not None:
            self._change(self.edits.put_back(selection))
            self._timeline.select(None)

    def toggle_sound(self) -> None:
        """Remove the sound, or put it back."""
        if self._info.has_sound:
            self._change(self.edits.with_sound(muted=not self.edits.muted))

    def undo(self) -> None:
        """Take back the last edit."""
        if self._step > 0 and not self.saving:
            self._move_to(self._step - 1)

    def redo(self) -> None:
        """Do again what was undone."""
        if self._step < len(self._history) - 1 and not self.saving:
            self._move_to(self._step + 1)

    # Saving

    def save_as(self) -> bool:
        """Ask for a name and start saving; return whether it started."""
        if self.saving:
            return False
        suffix = self._path.suffix.lower().lstrip(".")
        filters = dict(_SAVE_FILTERS)
        if suffix not in filters:
            suffix = "mp4"
        suggested = self._path.with_name(f"{self._path.stem} (edited).{suffix}")
        chosen, chosen_filter = QFileDialog.getSaveFileName(
            self,
            "Save video as",
            str(suggested),
            ";;".join(filters.values()),
            filters[suffix],
        )
        if not chosen:
            return False
        path = Path(chosen)
        if path.suffix.lower().lstrip(".") not in filters:
            extension = next(
                (name for name, text in filters.items() if text == chosen_filter),
                suffix,
            )
            path = path.with_name(f"{path.name}.{extension}")
        self.save_to(path)
        return True

    def save_to(self, path: Path) -> None:
        """Write the edited video to ``path``; ``saved`` follows."""
        if self.saving:
            return
        self.go_to(self._moment)  # Leave the processor to the encoder
        export = Export(self._path, self._info, self.edits, path)
        export.progressed.connect(
            lambda share: self._progress.setValue(round(share * 100))
        )
        export.finished.connect(self._on_export_finished)
        export.failed.connect(self._on_export_failed)
        export.cancelled.connect(lambda: self._end_export("Saving cancelled."))
        self._export, self._export_step = export, self._step
        self._progress.setValue(0)
        self._bars.setCurrentIndex(1)
        self._timeline.setEnabled(False)
        self._say("")
        export.start()

    def cancel_save(self) -> None:
        """Stop writing the file."""
        if self._export is not None:
            self._export.cancel()

    def _on_export_finished(self) -> None:
        export = self._export
        if export is None:
            return
        replaces_original = export.path.exists() and export.path.samefile(self._path)
        if replaces_original:
            self._stop_player()  # Windows keeps an open file from being replaced
        try:
            export.commit()
        except AppError as err:
            export.discard()
            self._end_export(str(err), error=True)
        else:
            self._saved_step = self._export_step
            if replaces_original:
                self._reload()
            self._end_export(f"Saved {export.path}")
            self.saved.emit(export.path)
        if self._player is None:
            self._start_player()
        if self._closing_after_save and not self.unsaved:
            self.close()
        self._closing_after_save = False

    def _reload(self) -> None:
        """Start over with the file that replaced the original."""
        self._info = VideoInfo.read(self._path)
        self._history = [Edits.none(self._info.duration)]
        self._step = self._saved_step = 0
        self._moment = 0.0
        self._timeline.select(None)
        self._timeline.show_moment(0.0)

    def _on_export_failed(self, message: str) -> None:
        self._end_export(message, error=True)

    def _end_export(self, message: str, *, error: bool = False) -> None:
        export, self._export = self._export, None
        if export is not None:
            export.wait()
            export.deleteLater()
        if error or message.startswith("Saving cancelled"):
            self._closing_after_save = False
        self._bars.setCurrentIndex(0)
        self._timeline.setEnabled(True)
        self._say(message, error=error)
        self._refresh()

    # Window

    @override
    def changeEvent(self, event: QEvent) -> None:
        """Redraw the icons when the theme changes."""
        super().changeEvent(event)
        if event.type() is QEvent.Type.PaletteChange and self._player is not None:
            self._show_playing()

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        """Ask about edits that would be lost."""
        if self.saving:
            event.ignore()
            self._say("Still saving. Cancel that first, or wait.", error=True)
            return
        if self.unsaved:
            self.raise_()
            prompt = ClosePrompt(f"Save the changes to “{self._path.name}” as a video?")
            choice = prompt.ask(self)
            if choice is CloseChoice.SAVE:
                self._closing_after_save = self.save_as()
            if choice is not CloseChoice.DISCARD:
                event.ignore()
                return
        self._stop_player()
        event.accept()
        self.closed.emit()

    def abandon(self) -> None:
        """Stop all work without asking, as the app is going away."""
        if self._export is not None:
            self._export.cancel()
            self._export.wait()
        self._stop_player()

    @override
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        """Accept files."""
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    @override
    def dropEvent(self, event: QDropEvent) -> None:
        """Open dropped files in windows of their own."""
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.open_requested.emit(Path(url.toLocalFile()))
        event.acceptProposedAction()
