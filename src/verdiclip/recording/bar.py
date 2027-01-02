"""The controls that float beside the area being recorded."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from enum import Enum, auto
from typing import Final, override

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QCloseEvent, QColor, QKeyEvent, QMouseEvent, QRegion
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from verdiclip.capture.models import ScreenGeometry
from verdiclip.design import CAPTURE_MARK, PANEL_TEXT
from verdiclip.editor.icons import IconFactory
from verdiclip.geometry import Rect
from verdiclip.platform.capture_exclusion import exclude_from_capture

_GAP: Final = 12
_OUTLINE: Final = 3
_ICON: Final = 20
_RECORDING: Final = QColor(229, 72, 77)
_MESSAGE_WIDTH: Final = 380
_SHEET: Final = """
QFrame#recordingBar { background: rgb(23, 27, 26);
  border: 1px solid rgb(74, 84, 80); }
QLabel { color: white; font-size: 14px; }
QLabel#message { color: #FFB4AB; }
QPushButton { min-height: 30px; padding: 3px 10px; border: 1px solid transparent;
  border-radius: 6px; background: rgb(50, 57, 55); color: white; font-size: 14px; }
QPushButton:hover { background: rgb(62, 70, 67); }
QPushButton:pressed { background: rgb(74, 84, 80); }
QPushButton:focus { border-color: #3CCB9F; }
QPushButton:checked { background: rgb(22, 74, 60); color: white;
  border-color: #3CCB9F; }
QPushButton:disabled { color: rgb(125, 137, 133); }
QPushButton#primary { background: #087F64; font-weight: 600; }
QPushButton#primary:hover { background: #0A7059; }
QPushButton#primary:focus { border-color: white; }
"""


class BarState(Enum):
    """What the bar offers."""

    READY = auto()  # Choose the sound, then record
    STARTING = auto()
    RECORDING = auto()
    PAUSED = auto()
    SAVING = auto()


def clock_text(seconds: float) -> str:
    """Return ``seconds`` as 0:07, 12:34, or 1:02:03."""
    minutes, rest = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{rest:02}" if hours else f"{minutes}:{rest:02}"


class RecordingBar(QFrame):
    """Start, pause, and stop a recording; choose its sound first.

    It asks Windows to keep it out of the recording.
    """

    record_requested = Signal()
    pause_requested = Signal()  # Or resume, when paused
    stop_requested = Signal()
    cancelled = Signal()
    sound_changed = Signal()

    def __init__(
        self,
        *,
        system_audio: bool,
        microphone: bool,
        exclude: Callable[[int], bool] = exclude_from_capture,
    ) -> None:
        super().__init__()
        self.setObjectName("recordingBar")
        self.setWindowTitle("VerdiClip recording")
        self.setStyleSheet(_SHEET)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self._icons = IconFactory(PANEL_TEXT)
        self._state = BarState.READY
        self._grabbed: QPoint | None = None
        self._exclude = exclude
        self._hidden_from_recordings = False

        self._record = self._button("Record", "", self.record_requested.emit)
        self._record.setObjectName("primary")
        self._record.setIcon(IconFactory(PANEL_TEXT).action("record"))
        self._record.setToolTip("Start recording (Enter)")
        self._system = self._toggle("System audio", on=system_audio)
        self._microphone = self._toggle("Microphone", on=microphone)
        self._cancel = self._button("", "close", self._on_cancel)
        self._cancel.setToolTip("Cancel (Esc)")
        self._cancel.setAccessibleName("Cancel")
        self._dot = QLabel("●")
        self._time = QLabel(clock_text(0))
        self._time.setAccessibleName("Recorded time")
        self._pause = self._button("Pause", "pause", self.pause_requested.emit)
        self._stop = self._button("Stop", "stop", self.stop_requested.emit)
        self._stop.setObjectName("primary")
        self._message = QLabel()
        self._message.setObjectName("message")
        self._message.setWordWrap(True)
        self._message.setFixedWidth(_MESSAGE_WIDTH)
        self._message.hide()

        row = QHBoxLayout()
        row.setSpacing(6)
        for widget in (
            self._record,
            self._system,
            self._microphone,
            self._cancel,
            self._dot,
            self._time,
            self._pause,
            self._stop,
        ):
            row.addWidget(widget)
        self._layout = layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self._message)
        layout.addLayout(row)
        self._show_sound()
        self.set_state(BarState.READY)

    def _button(self, text: str, icon: str, run: Callable[[], None]) -> QPushButton:
        button = QPushButton(text)
        if icon:
            button.setIcon(self._icons.action(icon))
        button.setIconSize(QSize(_ICON, _ICON))
        button.clicked.connect(lambda _checked=False: run())
        return button

    def _toggle(self, name: str, *, on: bool) -> QPushButton:
        button = QPushButton(name)
        button.setCheckable(True)
        button.setChecked(on)
        button.setIconSize(QSize(_ICON, _ICON))
        button.toggled.connect(self._on_toggled)
        return button

    def _on_toggled(self, _on: bool) -> None:  # noqa: FBT001 - Qt slot
        self._show_sound()
        self.show_message("")
        self.sound_changed.emit()

    def _show_sound(self) -> None:
        """Say which sound will be recorded, in more than color."""
        for button, glyph, what in (
            (self._system, "speaker", "what the speakers play"),
            (self._microphone, "microphone", "the microphone"),
        ):
            on = button.isChecked()
            button.setIcon(self._icons.action(glyph if on else f"{glyph}_off"))
            button.setToolTip(f"{'Records' if on else 'Does not record'} {what}")

    # Accessors

    @property
    def system_audio(self) -> bool:
        """Return whether to record what the speakers play."""
        return self._system.isChecked()

    @property
    def microphone(self) -> bool:
        """Return whether to record the microphone."""
        return self._microphone.isChecked()

    @property
    def state(self) -> BarState:
        """Return what the bar offers now."""
        return self._state

    def set_state(self, state: BarState) -> None:
        """Offer the controls for ``state``."""
        self._state = state
        ready = state in {BarState.READY, BarState.STARTING}
        for widget in (self._record, self._system, self._microphone, self._cancel):
            widget.setVisible(ready)
            widget.setEnabled(state is BarState.READY)
        for widget in (self._dot, self._time, self._pause, self._stop):
            widget.setVisible(not ready)
        running = state in {BarState.RECORDING, BarState.PAUSED}
        self._pause.setEnabled(running)
        self._stop.setEnabled(running)
        self._stop.setText("Saving…" if state is BarState.SAVING else "Stop")
        paused = state is BarState.PAUSED
        self._pause.setText("Resume" if paused else "Pause")
        self._pause.setIcon(self._icons.action("record" if paused else "pause"))
        color = _RECORDING if state is BarState.RECORDING else QColor(125, 137, 133)
        self._dot.setStyleSheet(f"color: {color.name()};")
        if state is not BarState.READY:
            self._message.hide()
        self._fit()

    def show_time(self, seconds: float) -> None:
        """Show how long the recording is."""
        text = clock_text(seconds)
        if text != self._time.text():
            self._time.setText(text)

    def show_message(self, text: str) -> None:
        """Say why recording didn't start ("" for nothing)."""
        if text == self._message.text() and self._message.isVisible() == bool(text):
            return
        self._message.setText(text)
        self._message.setVisible(bool(text))
        self._fit()

    def _fit(self) -> None:
        """Take the size of the controls, staying centered where it is."""
        before = self.geometry()
        self._layout.activate()
        self.adjustSize()
        if self.isVisible():
            self.move(
                before.center().x() - self.width() // 2,
                before.bottom() + 1 - self.height(),
            )

    # Window

    def open_beside(self, area: Rect, screens: Sequence[ScreenGeometry]) -> None:
        """Show below the physical ``area``, else above it, else inside it."""
        self._hidden_from_recordings = self._exclude(int(self.winId()))
        screen = next(
            (s for s in screens if s.physical.contains(area.center)),
            screens[0] if screens else None,
        )
        if screen is not None:
            self.move(beside(area, screen, self.sizeHint()))
        self.show()
        self.raise_()
        self.activateWindow()
        self._record.setFocus()

    def may_show_while_recording(
        self, area: Rect, screens: Sequence[ScreenGeometry]
    ) -> bool:
        """Return False if the recording would show this bar."""
        if self._hidden_from_recordings:
            return True
        here = self.geometry()
        for screen in screens:
            visible = area.intersected(screen.physical)
            if not visible.is_empty and here.intersects(on_desktop(visible, screen)):
                return False
        return True

    def _on_cancel(self) -> None:
        if self._state is BarState.READY:
            self.cancelled.emit()

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Enter records; Esc cancels, but never ends a running recording."""
        if event.key() == Qt.Key.Key_Escape:
            self._on_cancel()
        elif event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            focused = self.focusWidget()
            if self._state is BarState.READY:
                self.record_requested.emit()
            elif isinstance(focused, QPushButton):
                focused.click()
        else:
            super().keyPressEvent(event)

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        """Alt+F4 cancels before recording and stops a recording after."""
        event.ignore()
        if self._state is BarState.READY:
            self.cancelled.emit()
        elif self._state in {BarState.RECORDING, BarState.PAUSED}:
            self.stop_requested.emit()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Start dragging the bar out of the way."""
        if event.button() is Qt.MouseButton.LeftButton:
            self._grabbed = event.globalPosition().toPoint() - self.pos()

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Follow the drag."""
        if self._grabbed is not None:
            self.move(event.globalPosition().toPoint() - self._grabbed)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """End the drag."""
        del event
        self._grabbed = None


def on_desktop(physical: Rect, screen: ScreenGeometry) -> QRect:
    """Return ``physical`` in Qt's desktop coordinates, on ``screen``."""
    local = screen.local_rect(physical)
    return QRect(
        round(screen.logical.x + local.x),
        round(screen.logical.y + local.y),
        round(local.width),
        round(local.height),
    )


def beside(area: Rect, screen: ScreenGeometry, size: QSize) -> QPoint:
    """Return where a bar of ``size`` goes for ``area``, whole on ``screen``."""
    here = on_desktop(area.intersected(screen.physical), screen)
    desk = on_desktop(screen.physical, screen)
    below, above = here.bottom() + 1 + _GAP, here.top() - _GAP - size.height()
    if below + size.height() + _GAP <= desk.bottom():
        y = below
    elif above >= desk.top() + _GAP:
        y = above
    else:
        # Clear of the taskbar
        y = here.bottom() - 5 * _GAP - size.height()
    x = here.center().x() - size.width() // 2
    x = min(max(x, desk.left() + _GAP), desk.right() - size.width() - _GAP)
    return QPoint(x, max(y, desk.top() + _GAP))


class AreaOutline(QWidget):
    """A frame just outside the recorded area, on one monitor."""

    def __init__(
        self, *, exclude: Callable[[int], bool] = exclude_from_capture
    ) -> None:
        super().__init__()
        self._exclude = exclude
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAutoFillBackground(True)
        self.set_recording(on=False)

    def set_recording(self, *, on: bool) -> None:
        """Turn red while recording."""
        palette = self.palette()
        palette.setColor(self.backgroundRole(), _RECORDING if on else CAPTURE_MARK)
        self.setPalette(palette)

    def show_around(self, area: Rect, screen: ScreenGeometry) -> bool:
        """Show around the part of ``area`` on ``screen``; return whether shown."""
        visible = area.intersected(screen.physical)
        if visible.is_empty:
            return False
        inner = on_desktop(visible, screen)
        # Rounding must not put the frame over the area's last pixels
        clear = inner.adjusted(-1, -1, 1, 1)
        outer = clear.adjusted(-_OUTLINE, -_OUTLINE, _OUTLINE, _OUTLINE)
        outer = outer.intersected(on_desktop(screen.physical, screen))
        ring = QRegion(outer).subtracted(QRegion(clear))
        if ring.isEmpty():
            return False  # The whole monitor: no room for a frame
        self.setGeometry(outer)
        self.setMask(ring.translated(-outer.topLeft()))
        self._exclude(int(self.winId()))
        self.show()
        return True
