"""The strip under a video: where it is, what is selected, what is cut out."""

from __future__ import annotations

from enum import Enum, auto
from typing import Final, override

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from verdiclip.video.edits import SHORTEST, Edits, Span

_HEIGHT: Final = 64
_MARGIN: Final = 14  # Room for a handle at either end
_TRACK_TOP: Final = 12
_TRACK_HEIGHT: Final = 38
_GRAB: Final = 9  # Pixels around an edge that still take hold of it
_DRAG: Final = 4  # Pixels before a click becomes a selection
_SELECTED_ALPHA: Final = 70


def precise_time(seconds: float) -> str:
    """Return ``seconds`` as 0:07.3, 12:34.0, or 1:02:03.9."""
    tenths = int(max(0.0, seconds) * 10 + 1e-6)
    minutes, rest = divmod(tenths, 600)
    hours, minutes = divmod(minutes, 60)
    text = f"{rest // 10:02}.{rest % 10}"
    return f"{hours}:{minutes:02}:{text}" if hours else f"{minutes}:{text}"


class _Grip(Enum):
    """What a press took hold of."""

    NOTHING = auto()
    TRACK = auto()  # A click so far
    EDGE = auto()  # One side of the selection moves; ``_anchor`` stays


class Timeline(QWidget):
    """Click to go somewhere; drag to select; drag an edge to adjust."""

    sought = Signal(float)  # Moment of the original video
    selection_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._edits = Edits.none(1.0)
        self._moment = 0.0
        self._selection: Span | None = None
        self._grip = _Grip.NOTHING
        self._anchor = 0.0
        self._pressed_x = 0.0
        self.setMouseTracking(True)
        self.setAccessibleName("Timeline")
        self.setToolTip(
            "Click to go to a moment. Drag to select a part, or press I and O "
            "at its start and end. "
            "Double-click a cut part to select it."
        )
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    @override
    def sizeHint(self) -> QSize:
        """Return the fixed height."""
        return QSize(480, _HEIGHT)

    @override
    def minimumSizeHint(self) -> QSize:
        """Return the smallest useful strip."""
        return QSize(160, _HEIGHT)

    # State

    @property
    def selection(self) -> Span | None:
        """Return the selected part of the original video."""
        return self._selection

    def select(self, span: Span | None) -> None:
        """Select ``span``; one too short to use counts as none."""
        if span is not None:
            span = Span(max(0.0, span.start), min(self._edits.duration, span.end))
            if span.length < SHORTEST:
                span = None
        if span != self._selection:
            self._selection = span
            self.selection_changed.emit()
            self.update()

    def show_edits(self, edits: Edits) -> None:
        """Mark what ``edits`` leave out."""
        self._edits = edits
        self.update()

    def show_moment(self, moment: float) -> None:
        """Move the playhead."""
        self._moment = moment
        self.update()

    # Geometry

    def x_of(self, moment: float) -> float:
        """Return where ``moment`` is, in widget pixels."""
        return _MARGIN + moment / self._edits.duration * self._track_width()

    def moment_at(self, x: float) -> float:
        """Return the moment at widget pixel ``x``."""
        share = (x - _MARGIN) / self._track_width()
        return min(1.0, max(0.0, share)) * self._edits.duration

    def _track_width(self) -> float:
        return max(1.0, self.width() - 2 * _MARGIN)

    def _edge_at(self, x: float) -> float | None:
        """Return the opposite edge if ``x`` is on an edge of the selection."""
        if self._selection is None:
            return None
        start, end = self._selection.start, self._selection.end
        near, other = min(
            ((start, end), (end, start)), key=lambda each: abs(self.x_of(each[0]) - x)
        )
        return other if abs(self.x_of(near) - x) <= _GRAB else None

    # Mouse

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Take hold of an edge, or go to the spot."""
        if event.button() is not Qt.MouseButton.LeftButton:
            return
        x = event.position().x()
        self._pressed_x = x
        opposite = self._edge_at(x)
        if opposite is not None:
            self._grip, self._anchor = _Grip.EDGE, opposite
            return
        self._grip, self._anchor = _Grip.TRACK, self.moment_at(x)
        self.sought.emit(self._anchor)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Select from the press to here."""
        x = event.position().x()
        if self._grip is _Grip.TRACK and abs(x - self._pressed_x) >= _DRAG:
            self._grip = _Grip.EDGE
        if self._grip is _Grip.EDGE:
            moment = self.moment_at(x)
            self.select(Span.between(self._anchor, moment))
            self.sought.emit(moment)
            return
        on_edge = self._grip is _Grip.NOTHING and self._edge_at(x) is not None
        self.setCursor(
            Qt.CursorShape.SizeHorCursor if on_edge else Qt.CursorShape.ArrowCursor
        )

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Drop the selection after a plain click outside it."""
        if event.button() is not Qt.MouseButton.LeftButton:
            return
        grip, self._grip = self._grip, _Grip.NOTHING
        chosen = self._selection
        if (
            grip is _Grip.TRACK
            and chosen is not None
            and not chosen.start <= self._anchor <= chosen.end
        ):
            self.select(None)

    @override
    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Select the cut part, or the part between cuts, under the pointer."""
        if event.button() is not Qt.MouseButton.LeftButton:
            return
        moment = self.moment_at(event.position().x())
        for span in (*self._edits.removed, *self._edits.kept):
            if span.start <= moment <= span.end:
                self.select(span)
                return

    # Painting

    def _box(self, span: Span) -> QRectF:
        left, right = self.x_of(span.start), self.x_of(span.end)
        return QRectF(left, _TRACK_TOP, max(1.0, right - left), _TRACK_HEIGHT)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Paint kept parts solid, cut parts hatched, then selection and playhead."""
        palette = self.palette()
        accent = palette.color(QPalette.ColorRole.Highlight)
        outline = palette.color(QPalette.ColorRole.Dark)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        whole = self._box(Span(0.0, self._edits.duration))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(palette.color(QPalette.ColorRole.Base))
        painter.drawRoundedRect(whole, 4, 4)
        painter.setBrush(QBrush(outline, Qt.BrushStyle.BDiagPattern))
        for span in self._edits.removed:
            painter.drawRect(self._box(span))
        painter.setBrush(palette.color(QPalette.ColorRole.Mid))
        for span in self._edits.kept:
            painter.drawRoundedRect(self._box(span), 4, 4)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(outline, 1))
        painter.drawRoundedRect(whole, 4, 4)
        if self._selection is not None:
            self._paint_selection(painter, self._box(self._selection), accent)
        self._paint_playhead(painter, palette.color(QPalette.ColorRole.WindowText))

    @staticmethod
    def _paint_selection(painter: QPainter, box: QRectF, accent: QColor) -> None:
        tint = QColor(accent)
        tint.setAlpha(_SELECTED_ALPHA)
        painter.setPen(QPen(accent, 2))
        painter.setBrush(tint)
        painter.drawRect(box)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        for x in (box.left(), box.right()):
            handle = QRectF(x - 4, box.center().y() - 11, 8, 22)
            painter.drawRoundedRect(handle, 3, 3)

    def _paint_playhead(self, painter: QPainter, ink: QColor) -> None:
        x = self.x_of(self._moment)
        painter.setPen(QPen(ink, 2))
        bottom = _TRACK_TOP + _TRACK_HEIGHT + 6
        painter.drawLine(QPointF(x, _TRACK_TOP - 4), QPointF(x, bottom))
        painter.setBrush(ink)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(x, _TRACK_TOP - 5), 5, 5)
