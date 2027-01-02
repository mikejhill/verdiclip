"""Where the grip that turns a selected annotation sits, and what it turns to."""

from __future__ import annotations

import math
from enum import Enum
from typing import Final

from verdiclip.document.annotations import Geometry, Turnable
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
    """One place for a grip: outside an edge of the annotation, or inside it.

    ``spot`` puts it at that point of the upright annotation, off every edge.
    """

    def __init__(
        self, side: GripSide, *, inside: bool = False, spot: Point | None = None
    ) -> None:
        self.side = side
        self.inside = inside
        self.spot = spot

    def points(self, target: Turnable, scale: float) -> tuple[Point, Point]:
        """Return where the grip's stem starts and its center, on the image.

        ``scale`` is image pixels per screen pixel.
        """
        if self.spot is not None:
            shown = target.turned(self.spot)
            return shown, shown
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
        fills the view has no room around it, so its grip goes inside, and one
        with every edge out of view has it in the part that shows.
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
            GripPlace._in_part_shown(target, scale, view) or places[0],
        )

    @staticmethod
    def _in_part_shown(target: Turnable, scale: float, view: Rect) -> GripPlace | None:
        """Return a place near the view's edge where ``target`` covers it, if any.

        The farthest from the center is used: a drag there turns most finely.
        """
        inner = view.adjusted(-GRIP_GAP_PX * scale)
        spots = [target.to_upright(p) for p in Geometry.box_handles(inner).values()]
        covered = [p for p in spots if target.upright_bounds.contains(p)]
        if not covered:
            return None
        center = target.frame.center
        spot = max(covered, key=center.distance_to)
        return GripPlace(GripSide.TOP, inside=True, spot=spot)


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
