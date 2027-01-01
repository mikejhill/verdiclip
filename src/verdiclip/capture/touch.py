"""What a finger has selected on the capture overlay, before it is confirmed.

A finger has no hover, no modifier keys and a wide contact, so touch selects
first and captures only when confirmed (see "Touch" in the UX contract).
Positions are physical desktop pixels.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum, auto
from typing import Final

from verdiclip.capture.gestures import ClickAction, ClickGestures, ClickTarget
from verdiclip.capture.pointer import pixels_between
from verdiclip.geometry import Point, Rect
from verdiclip.touch.contact import HANDLE_REACH, TOUCH_HANDLE_PX, TOUCH_SLOP

MIN_AREA: Final = 3.0  # Physical pixels, like a mouse drag
READOUT_CLEARANCE: Final = 72.0  # Logical pixels between the readout and a finger

type Corner = tuple[int, int]  # -1 left/top, 1 right/bottom

# Of the monitor, best first: upper left, upper right, lower left, lower right
CORNERS: Final[tuple[Corner, ...]] = ((-1, -1), (1, -1), (-1, 1), (1, 1))


@dataclass(frozen=True, slots=True)
class Handle:
    """An edge or corner of the area: -1 left/top, 0 middle, 1 right/bottom."""

    h: int
    v: int

    def on(self, area: Rect) -> Point:
        """Return where this handle sits on ``area``."""
        return Point(
            area.x + area.width * (self.h + 1) / 2,
            area.y + area.height * (self.v + 1) / 2,
        )

    def dragged(self, area: Rect, delta: Point) -> Rect:
        """Return ``area`` with this handle moved; crossing over flips it."""
        left, top, right, bottom = area.left, area.top, area.right, area.bottom
        if self.h < 0:
            left += delta.x
        elif self.h > 0:
            right += delta.x
        if self.v < 0:
            top += delta.y
        elif self.v > 0:
            bottom += delta.y
        return Rect.from_points(Point(left, top), Point(right, bottom))


HANDLES: Final = tuple(
    Handle(h, v) for v in (-1, 0, 1) for h in (-1, 0, 1) if (h, v) != (0, 0)
)


def handle_at(area: Rect, at: Point, reach: float) -> Handle | None:
    """Return the handle of ``area`` nearest to ``at`` within ``reach``.

    The middle third of the area never belongs to a handle, so a small area
    can still be moved.
    """
    middle = Rect(
        area.x + area.width / 3,
        area.y + area.height / 3,
        area.width / 3,
        area.height / 3,
    )
    if middle.contains(at):
        return None
    nearest = min(HANDLES, key=lambda handle: handle.on(area).distance_to(at))
    return nearest if nearest.on(area).distance_to(at) <= reach else None


@dataclass(frozen=True, slots=True)
class Picked:
    """What Capture would take: an area drawn, or what lies under a tap."""

    at: Point
    area: Rect | None = None


class _Drag(Enum):
    """What the finger that is down is doing."""

    DRAW = auto()
    MOVE = auto()
    RESIZE = auto()


class TouchSelection:
    """Turn one finger's contact into a selection that waits for confirmation."""

    def __init__(self) -> None:
        self._active = False
        self._picked: Picked | None = None
        self._before: Picked | None = None  # Restored if the contact comes to nothing
        self._drag: _Drag | None = None
        self._handle: Handle | None = None
        self._start = self._finger = Point(0, 0)
        self._slop = TOUCH_SLOP
        self._moved = False
        self._bounds: Rect | None = None

    @property
    def active(self) -> bool:
        """True from the first touch until the mouse takes over."""
        return self._active

    @property
    def picked(self) -> Picked | None:
        """Return the selection so far."""
        return self._picked

    @property
    def down(self) -> bool:
        """True while the finger is on the screen."""
        return self._drag is not None

    @property
    def finger(self) -> Point | None:
        """Return the finger's position while it is adjusting the selection."""
        return self._finger if self.down and self._moved else None

    @property
    def focus(self) -> Point | None:
        """Return the point being placed, which the magnifier should show.

        For a right or bottom edge that is the last pixel inside the area.
        """
        if not self.down or not self._moved or self._drag is _Drag.MOVE:
            return None
        if self._handle is None:
            return self._finger
        area = self._picked.area if self._picked is not None else None
        if area is None:
            return None
        start = self._before.area if self._before is not None else None
        placed = self._handle.on(start) if start is not None else self._finger
        travel = self._travel()
        along = Point(travel.x * abs(self._handle.h), travel.y * abs(self._handle.v))
        edge = _clamped(placed + along, self._bounds)
        if start is None:
            return edge
        return Point(
            _edge_pixel(edge.x, self._handle.h, start.left, start.right),
            _edge_pixel(edge.y, self._handle.v, start.top, start.bottom),
        )

    @property
    def readout_corner(self) -> Corner:
        """Return the monitor corner where the readout belongs in this drag."""
        return readout_corner(self._handle)

    @property
    def moving(self) -> tuple[Point, ...]:
        """Return the corners of the area that move with the finger."""
        area = self._picked.area if self._picked is not None else None
        if not self.down or not self._moved or area is None:
            return ()
        fixed_x, fixed_y = (self._start.x,), (self._start.y,)
        old = self._before.area if self._before is not None else None
        if self._handle is not None and old is not None:
            fixed_x = _still(self._handle.h, old.left, old.right)
            fixed_y = _still(self._handle.v, old.top, old.bottom)
        return tuple(
            Point(x, y)
            for x in (area.left, area.right)
            for y in (area.top, area.bottom)
            if not (_among(x, fixed_x) and _among(y, fixed_y))
        )

    def pick(self, at: Point) -> None:
        """Select what lies under a tap at ``at``."""
        self._picked = Picked(at)

    def press(self, at: Point, scale: float, bounds: Rect) -> None:
        """Put the finger down: on a handle, inside the area, or anywhere else."""
        self._active = True
        self._before = self._picked
        self._start = self._finger = at
        self._slop = TOUCH_SLOP * scale
        self._bounds = bounds
        self._handle = None
        self._drag = _Drag.DRAW
        area = self._picked.area if self._picked is not None else None
        if area is not None:
            self._handle = handle_at(area, at, HANDLE_REACH * scale)
            if self._handle is not None:
                self._drag = _Drag.RESIZE
            elif area.contains(at):
                self._drag = _Drag.MOVE
        # Taking a handle is deliberate, so it follows the finger at once
        self._moved = self._handle is not None

    def move(self, at: Point) -> None:
        """Drag; ignored until the finger leaves the wobble of a tap."""
        if self._drag is None:
            return
        self._finger = at
        if not self._moved and self._start.distance_to(at) < self._slop:
            return
        self._moved = True
        area = self._dragged()
        if self._drag is _Drag.DRAW or not _too_thin(area):
            self._picked = Picked(at, area)

    def release(self, at: Point) -> bool:
        """Lift the finger; return True if it was a tap that picks a new target."""
        if self._drag is None:
            return False
        self.move(at)
        drag, moved = self._drag, self._moved
        self._drag = None
        area = self._picked.area if self._picked is not None else None
        if drag is _Drag.DRAW and moved and (area is None or _too_thin(area)):
            self._picked = self._before
        return drag is _Drag.DRAW and not moved

    def is_tap(self, at: Point) -> bool:
        """Return True if lifting at ``at`` would be a tap, not a drag."""
        return self.down and self._start.distance_to(at) < self._slop

    def abandon(self) -> None:
        """Windows took the contact away: return to the selection before it."""
        if self._drag is not None:
            self._drag = None
            self._picked = self._before

    def _travel(self) -> Point:
        """Return how far the finger went, in whole pixels."""
        delta = self._finger - self._start
        return Point(round(delta.x), round(delta.y))

    def _dragged(self) -> Rect:
        """Return the area the finger's position gives, kept on the desktop."""
        bounds = self._bounds
        old = self._before.area if self._before is not None else None
        if self._drag is _Drag.DRAW or old is None:
            area = pixels_between(self._start, self._finger)
        elif self._handle is not None:
            area = self._handle.dragged(old, self._travel())
        else:
            moved = old.translated(self._travel())
            if bounds is None:
                return moved
            x = min(max(moved.x, bounds.left), bounds.right - moved.width)
            y = min(max(moved.y, bounds.top), bounds.bottom - moved.height)
            return Rect(x, y, moved.width, moved.height)
        return area if bounds is None else area.intersected(bounds)


def readout_corner(handle: Handle | None) -> Corner:
    """Return where the readout belongs while ``handle`` is dragged.

    Opposite a corner; for an edge, the first corner in ``CORNERS`` that is not
    at an end of that edge. A new area has no handle and takes the first.
    """
    if handle is None:
        return CORNERS[0]
    return next(
        corner
        for corner in CORNERS
        if (handle.h == 0 or corner[0] == -handle.h)
        and (handle.v == 0 or corner[1] == -handle.v)
    )


def place_readout(
    home: Corner, box: Point, within: Rect, finger: Point, moving: Sequence[Point]
) -> Point:
    """Return the top left for a readout of size ``box`` inside ``within``.

    It is at ``home`` unless the finger is near or a ``moving`` corner of the
    area is under it. Only for that long it is in the opposite corner, or if
    that is no better, in the first of ``CORNERS`` that is clear.
    """
    spots = [
        Point(
            within.left if h < 0 else within.right - box.x,
            within.top if v < 0 else within.bottom - box.y,
        )
        for h, v in (home, (-home[0], -home[1]), *CORNERS)
    ]
    away = [at for at in spots if not _near(at, box, finger, READOUT_CLEARANCE)]
    clear = [
        at
        for at in away
        if not any(_near(at, box, corner, TOUCH_HANDLE_PX / 2) for corner in moving)
    ]
    return (clear or away or spots)[0]


def _near(spot: Point, box: Point, at: Point, distance: float) -> bool:
    """Return True if ``at`` is within ``distance`` of a readout at ``spot``."""
    return Rect(
        spot.x - distance,
        spot.y - distance,
        box.x + 2 * distance,
        box.y + 2 * distance,
    ).contains(at)


def _still(side: int, low: float, high: float) -> tuple[float, ...]:
    """Return the edges that stay when the handle on ``side`` is dragged."""
    if side == 0:
        return (low, high)
    return (high,) if side < 0 else (low,)


def _edge_pixel(edge: float, side: int, low: float, high: float) -> float:
    """Return the pixel inside an area whose dragged ``edge`` started on ``side``.

    An area's right and bottom edges are one past its last pixel. Dragged
    across the edge that stays, an edge changes sides.
    """
    if side == 0:
        return edge
    fixed = high if side < 0 else low
    return edge - 1 if edge > fixed else edge


def _among(value: float, edges: tuple[float, ...]) -> bool:
    """Return True if ``value`` is one of ``edges``, give or take rounding."""
    return any(abs(value - edge) <= 1 for edge in edges)


def _too_thin(area: Rect) -> bool:
    """Return True if ``area`` is not worth capturing."""
    return area.width < MIN_AREA or area.height < MIN_AREA


def _clamped(point: Point, bounds: Rect | None) -> Point:
    """Return ``point`` kept inside ``bounds``."""
    if bounds is None:
        return point
    return Point(
        min(max(point.x, bounds.left), bounds.right),
        min(max(point.y, bounds.top), bounds.bottom),
    )


def touch_actions(
    gestures: ClickGestures, *, drawn: bool
) -> tuple[tuple[str, ClickAction], ...]:
    """Return the labelled Settings → Modifiers actions a finger can choose.

    A drawn area always captures itself, so only where it goes matters there.
    Actions that repeat another, or do what Capture does, are left out.
    """
    actions: dict[str, ClickAction] = {}
    for name in gestures.combos():
        action = gestures.action(name)
        if drawn:
            action = ClickAction(ClickTarget.WINDOW, action.output)
        if not action.is_plain:
            actions.setdefault(action.describe(), action)
    return tuple(actions.items())
