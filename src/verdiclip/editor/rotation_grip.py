"""Where the grip that turns a selected annotation sits, and what it turns to."""

from __future__ import annotations

import math
from enum import Enum
from typing import Final

from verdiclip.document.annotations import Turnable
from verdiclip.geometry import Point, Rect

GRIP_GAP_PX: Final = 26.0  # From the annotation's outline to the grip's center
GRIP_MARGIN_PX: Final = 8.0  # The grip must be at least this far inside the view
SNAP_STEP: Final = 15.0  # Degrees, with Shift
TOUCH_SNAP: Final = 3.0  # A finger has no Shift, so it settles on quarter turns


class GripSide(Enum):
    """The edge a grip stands on, as the direction from the center to it."""

    TOP = (0, -1)
    BOTTOM = (0, 1)
    RIGHT = (1, 0)
    LEFT = (-1, 0)


class GripPlace:
    """One place for a grip: outside an edge of the annotation, or inside it."""

    def __init__(self, side: GripSide, *, inside: bool = False) -> None:
        self.side = side
        self.inside = inside

    def points(self, target: Turnable, scale: float) -> tuple[Point, Point]:
        """Return where the grip's stem starts and its center, on the image.

        ``scale`` is image pixels per screen pixel.
        """
        area = target.upright_bounds
        across, down = self.side.value
        gap = GRIP_GAP_PX * scale * (-1 if self.inside else 1)
        edge = Point(
            area.center.x + across * area.width / 2,
            area.center.y + down * area.height / 2,
        )
        grip = Point(edge.x + across * gap, edge.y + down * gap)
        return target.turned(edge), target.turned(grip)

    @staticmethod
    def choose(target: Turnable, scale: float, view: Rect | None) -> GripPlace:
        """Return the first place whose grip can be seen in ``view``.

        That is above the annotation unless something is in the way. One that
        fills the view has no room around it, so its grip goes inside.
        """
        places = [
            GripPlace(side, inside=inside)
            for inside in (False, True)
            for side in GripSide
        ]
        if view is None:
            return places[0]
        shown = view.adjusted(-GRIP_MARGIN_PX * scale)
        return next(
            (p for p in places if shown.contains(p.points(target, scale)[1])),
            places[0],
        )


class Turn:
    """One drag of the grip: the annotation follows the pointer round its center."""

    def __init__(self, target: Turnable, start: Point, place: GripPlace) -> None:
        self._target = target
        self._start = self._bearing(start)
        self.place = place

    def to(self, point: Point, *, snap: bool, touch: bool) -> Turnable:
        """Return the annotation turned as far as the pointer has gone round."""
        angle = self._target.angle + self._bearing(point) - self._start
        if snap:
            angle = round(angle / SNAP_STEP) * SNAP_STEP
        elif touch:
            quarter = round(angle / 90) * 90
            if abs(angle - quarter) <= TOUCH_SNAP:
                angle = quarter
        return self._target.with_angle(angle)

    def _bearing(self, point: Point) -> float:
        """Return the direction of ``point`` from the center, in degrees."""
        center = self._target.frame.center
        return math.degrees(math.atan2(point.y - center.y, point.x - center.x))
