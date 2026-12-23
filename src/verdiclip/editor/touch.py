"""Fingers on the canvas: one acts with the tool, two pan and zoom.

The tool sees nothing until the contact is clearly a tap or a drag, so the
first finger of a pinch never leaves a mark (see "Touch" in the UX contract).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum, auto
from typing import Final, Protocol

from PySide6.QtCore import QElapsedTimer, QEvent, QPointF
from PySide6.QtGui import QEventPoint, QGuiApplication, QTouchEvent

from verdiclip.geometry import Point
from verdiclip.touch.contact import TOUCH_SLOP, HoldTimer

DOUBLE_TAP_REACH: Final = 40.0  # Two taps rarely land on the same spot
PINCH_SLOP: Final = 24.0  # Fingers drift this far apart while panning


class TouchCanvas(Protocol):
    """What the canvas does for a finger. Positions are viewport pixels."""

    @property
    def zoom(self) -> float:
        """Return the zoom factor."""

    @property
    def finger_draws(self) -> bool:
        """True if the active tool does something with a drag."""

    def to_image(self, pos: QPointF) -> Point:
        """Map viewport coordinates to image coordinates."""

    def finger_press(self, pos: QPointF) -> None:
        """Start the tool's gesture."""

    def finger_move(self, pos: QPointF) -> None:
        """Continue the tool's gesture."""

    def finger_release(self, pos: QPointF) -> None:
        """Finish the tool's gesture."""

    def finger_cancel(self) -> None:
        """Abandon the tool's gesture, as Esc would."""

    def finger_double_tap(self, pos: QPointF) -> None:
        """Act on a double-tap."""

    def finger_hold(self, pos: QPointF) -> None:
        """Offer the commands for what was held."""

    def hold_point(self, point: Point, pos: QPointF, zoom: float) -> None:
        """Zoom to ``zoom`` and scroll so image ``point`` shows at ``pos``."""


class _Phase(Enum):
    """What the fingers on the screen are doing."""

    IDLE = auto()
    WAITING = auto()  # One finger, not yet a drag
    ACTING = auto()  # One finger, the tool follows it
    NAVIGATING = auto()  # Two fingers
    SPENT = auto()  # Nothing more until every finger has lifted


@dataclass(slots=True)
class _Pinch:
    """Two fingers and the image point between them."""

    ids: tuple[int, int]
    point: Point
    spread: float
    zoom: float
    zooming: bool = False


class CanvasTouch:
    """Turn touch events into tool gestures, navigation, or the hold menu."""

    def __init__(self, canvas: TouchCanvas) -> None:
        self._canvas = canvas
        self._phase = _Phase.IDLE
        self._finger = -1
        self._start = QPointF()
        self._hold = HoldTimer()
        self._pinch: _Pinch | None = None
        self._last_tap: QPointF | None = None
        self._since_tap = QElapsedTimer()

    @property
    def acting(self) -> bool:
        """True while the tool follows a finger."""
        return self._phase is _Phase.ACTING

    @property
    def down(self) -> bool:
        """True while any finger is on the canvas."""
        return self._phase is not _Phase.IDLE

    def reset(self) -> None:
        """Forget the fingers without touching the tool."""
        self._phase = _Phase.IDLE
        self._pinch = None
        self._last_tap = None

    def handle(self, event: QTouchEvent) -> None:
        """Follow one touch event."""
        kind = event.type()
        if kind == QEvent.Type.TouchCancel:
            if self.acting:
                self._canvas.finger_cancel()
            self.reset()
            return
        down = [p for p in event.points() if p.state() != QEventPoint.State.Released]
        if kind == QEvent.Type.TouchBegin and down:
            self._begin(down[0])
        if len(down) > 1 and self._phase is not _Phase.IDLE:
            self._navigate(down)
        elif self._phase is _Phase.NAVIGATING:
            self._phase = _Phase.SPENT  # The finger left behind does nothing
        else:
            self._follow(event)
        if kind == QEvent.Type.TouchEnd:
            self._phase = _Phase.IDLE
            self._pinch = None

    def _begin(self, point: QEventPoint) -> None:
        """Wait to see what the first finger does."""
        self._phase = _Phase.WAITING
        self._finger = point.id()
        self._start = point.position()
        self._hold.start()

    def _follow(self, event: QTouchEvent) -> None:
        """Drag with the tool once past the wobble of a tap, or lift."""
        point = next((p for p in event.points() if p.id() == self._finger), None)
        if point is None or self._phase not in {_Phase.WAITING, _Phase.ACTING}:
            return
        pos = point.position()
        if self._phase is _Phase.WAITING and _distance(pos, self._start) >= TOUCH_SLOP:
            self._last_tap = None
            if not self._canvas.finger_draws:
                self._phase = _Phase.SPENT
                return
            self._phase = _Phase.ACTING
            self._canvas.finger_press(self._start)
        lifted = point.state() == QEventPoint.State.Released
        if self._phase is _Phase.ACTING:
            if lifted:
                self._phase = _Phase.IDLE
                self._canvas.finger_release(pos)
            else:
                self._canvas.finger_move(pos)
        elif lifted:
            self._phase = _Phase.IDLE
            self._tap()

    def _tap(self) -> None:
        """Hold, double-tap or tap where the finger went down."""
        last, self._last_tap = self._last_tap, None
        if self._hold.held:
            self._canvas.finger_hold(self._start)
            return
        interval = QGuiApplication.styleHints().mouseDoubleClickInterval()
        if (
            last is not None
            and self._since_tap.elapsed() < interval
            and _distance(last, self._start) <= DOUBLE_TAP_REACH
        ):
            self._canvas.finger_double_tap(self._start)
            return
        self._last_tap = self._start
        self._since_tap.start()
        self._canvas.finger_press(self._start)
        self._canvas.finger_release(self._start)

    def _navigate(self, points: Sequence[QEventPoint]) -> None:
        """Keep the image under two fingers; spreading them zooms."""
        if self.acting:
            self._canvas.finger_cancel()
        self._phase = _Phase.NAVIGATING
        self._last_tap = None
        a, b = points[0], points[1]
        center = (a.position() + b.position()) / 2
        spread = max(1.0, _distance(a.position(), b.position()))
        pinch = self._pinch
        if pinch is None or pinch.ids != (a.id(), b.id()):
            self._pinch = _Pinch(
                (a.id(), b.id()),
                self._canvas.to_image(center),
                spread,
                self._canvas.zoom,
            )
            return
        if not pinch.zooming and abs(spread - pinch.spread) >= PINCH_SLOP:
            pinch.zooming = True
            # Zoom by what lies beyond the slop, so the image does not jump
            pinch.spread += math.copysign(PINCH_SLOP, spread - pinch.spread)
        zoom = pinch.zoom * (spread / pinch.spread if pinch.zooming else 1.0)
        self._canvas.hold_point(pinch.point, center, zoom)


def _distance(a: QPointF, b: QPointF) -> float:
    """Return the distance between two viewport positions."""
    return Point(a.x(), a.y()).distance_to(Point(b.x(), b.y()))
