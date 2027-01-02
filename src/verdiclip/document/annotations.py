"""Immutable annotation values: geometry, handles, and hit testing.

Each annotation type owns everything that depends on its shape, so adding a
type means adding one class here plus its drawing in the renderer.
"""

from __future__ import annotations

import math
import re
import unicodedata
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import ClassVar, Final, Self, override

from verdiclip.document.rich_text import RichText, TextSpan
from verdiclip.document.style import Style
from verdiclip.geometry import Affine, Point, Rect

type JsonValue = (
    str | int | float | bool | list[JsonValue] | dict[str, JsonValue] | None
)
type JsonObject = dict[str, JsonValue]

MIN_COUNTER_RADIUS: Final = 8
HALF_TURN: Final = 180.0
MIN_EMOJI_SIZE: Final = 8.0
MAX_EMOJI_LENGTH: Final = 32  # Joined emojis, such as families, take several
# A symbol, then how to show it: in color, or in a skin tone
_EMOJI_PART: Final = re.compile("[^\x00-\x7f](\ufe0f|[\U0001f3fb-\U0001f3ff])?")
_KEYCAP_OR_FLAG: Final = re.compile(
    "[0-9#*]\ufe0f?\u20e3"
    "|[\U0001f1e6-\U0001f1ff]{2}"
    "|\U0001f3f4[\U000e0020-\U000e007e]+\U000e007f"
)
_SYMBOLS: Final = ("So", "Sm")
# Emojis that Unicode files under punctuation or letters
_ODD_ONES: Final = "\u203c\u2049\u2139\u3030\u303d"
# The least size a counter is drawn at, whose number is still readable
MIN_DRAWN_COUNTER_RADIUS: Final = 6.0


class AnnotationKind(StrEnum):
    """Every annotation type the editor can create."""

    RECTANGLE = "rectangle"
    ELLIPSE = "ellipse"
    LINE = "line"
    ARROW = "arrow"
    TEXT = "text"
    COUNTER = "counter"
    HIGHLIGHT = "highlight"
    BRUSH_HIGHLIGHT = "brush_highlight"
    OBFUSCATE = "obfuscate"
    FREEHAND = "freehand"
    EMOJI = "emoji"


class HandleRole(StrEnum):
    """A draggable handle on a selected annotation."""

    TOP_LEFT = "top_left"
    TOP = "top"
    TOP_RIGHT = "top_right"
    RIGHT = "right"
    BOTTOM_RIGHT = "bottom_right"
    BOTTOM = "bottom"
    BOTTOM_LEFT = "bottom_left"
    LEFT = "left"
    START = "start"
    END = "end"
    ROTATE = "rotate"


@dataclass(frozen=True, slots=True, kw_only=True)
class Annotation(ABC):
    """Base class for all annotations; coordinates are original-image pixels."""

    kind: ClassVar[AnnotationKind]
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    style: Style = field(default_factory=Style)

    @property
    @abstractmethod
    def bounds(self) -> Rect:
        """Return the visual bounds, including stroke width."""

    @abstractmethod
    def hit_test(self, point: Point, tolerance: float) -> bool:
        """Return True if ``point`` is on the annotation (within ``tolerance``)."""

    @abstractmethod
    def translated(self, delta: Point) -> Self:
        """Return a copy moved by ``delta``."""

    @abstractmethod
    def handles(self) -> dict[HandleRole, Point]:
        """Return the handle positions shown when selected."""

    @abstractmethod
    def with_handle_moved(
        self, role: HandleRole, point: Point, *, constrain: bool
    ) -> Self:
        """Return a copy with handle ``role`` dragged to ``point``."""

    @abstractmethod
    def geometry_json(self) -> JsonObject:
        """Return the type-specific fields for encoding."""

    @abstractmethod
    def mapped(self, transform: Affine) -> Self:
        """Return a copy with only the geometry mapped by ``transform``."""

    def transformed(self, transform: Affine) -> Self:
        """Return a copy mapped by ``transform``, scaling strokes and fonts too."""
        moved = self.mapped(transform)
        scale = transform.scale
        if math.isclose(scale, 1.0):
            return moved
        return replace(moved, style=self.style.scaled(scale))

    def with_style(self, style: Style) -> Self:
        """Return a copy drawn with ``style``."""
        return replace(self, style=style)

    def with_new_id(self) -> Self:
        """Return a copy with a fresh identity (for paste/duplicate)."""
        return replace(self, id=uuid.uuid4().hex)


# Shared geometry helpers


class Geometry:
    """Stateless geometry helpers shared by annotation types."""

    @staticmethod
    def distance_to_segment(point: Point, start: Point, end: Point) -> float:
        """Return the distance from ``point`` to the segment ``start``-``end``."""
        dx = end.x - start.x
        dy = end.y - start.y
        length_sq = dx * dx + dy * dy
        if length_sq == 0:
            return point.distance_to(start)
        t = ((point.x - start.x) * dx + (point.y - start.y) * dy) / length_sq
        t = max(0.0, min(1.0, t))
        return point.distance_to(Point(start.x + t * dx, start.y + t * dy))

    @staticmethod
    def box_handles(rect: Rect) -> dict[HandleRole, Point]:
        """Return the eight edge and corner handles of ``rect``."""
        c = rect.center
        return {
            HandleRole.TOP_LEFT: rect.top_left,
            HandleRole.TOP: Point(c.x, rect.top),
            HandleRole.TOP_RIGHT: Point(rect.right, rect.top),
            HandleRole.RIGHT: Point(rect.right, c.y),
            HandleRole.BOTTOM_RIGHT: rect.bottom_right,
            HandleRole.BOTTOM: Point(c.x, rect.bottom),
            HandleRole.BOTTOM_LEFT: Point(rect.left, rect.bottom),
            HandleRole.LEFT: Point(rect.left, c.y),
        }

    @staticmethod
    def resize_box(
        rect: Rect, role: HandleRole, point: Point, *, constrain: bool
    ) -> Rect:
        """Return ``rect`` with the edge or corner ``role`` dragged to ``point``."""
        left, top, right, bottom = rect.left, rect.top, rect.right, rect.bottom
        if role in (HandleRole.TOP_LEFT, HandleRole.LEFT, HandleRole.BOTTOM_LEFT):
            left = point.x
        if role in (HandleRole.TOP_RIGHT, HandleRole.RIGHT, HandleRole.BOTTOM_RIGHT):
            right = point.x
        if role in (HandleRole.TOP_LEFT, HandleRole.TOP, HandleRole.TOP_RIGHT):
            top = point.y
        if role in (HandleRole.BOTTOM_LEFT, HandleRole.BOTTOM, HandleRole.BOTTOM_RIGHT):
            bottom = point.y
        if constrain and not rect.is_empty:
            return Geometry._in_proportion(rect, role, point)
        return Rect.from_points(Point(left, top), Point(right, bottom))

    @staticmethod
    def _in_proportion(rect: Rect, role: HandleRole, point: Point) -> Rect:
        """Return ``rect`` scaled by dragging ``role`` to ``point``.

        The opposite corner stays, or for an edge the middle of the opposite one.
        """
        handles = Geometry.box_handles(rect)
        anchor = handles[Geometry.OPPOSITE[role]]
        grabbed = handles[role]
        across = (point.x - anchor.x) / (grabbed.x - anchor.x or math.inf)
        down = (point.y - anchor.y) / (grabbed.y - anchor.y or math.inf)
        scale = max(abs(across), abs(down))
        width, height = rect.width * scale, rect.height * scale
        # Dragging past the anchor puts the box on its other side
        toward = Point(
            math.copysign(1, across) * (grabbed.x - anchor.x) / rect.width,
            math.copysign(1, down) * (grabbed.y - anchor.y) / rect.height,
        )
        center = Point(
            anchor.x + toward.x * width / 2, anchor.y + toward.y * height / 2
        )
        return Rect(center.x - width / 2, center.y - height / 2, width, height)

    CORNERS: ClassVar[frozenset[HandleRole]] = frozenset(
        {
            HandleRole.TOP_LEFT,
            HandleRole.TOP_RIGHT,
            HandleRole.BOTTOM_LEFT,
            HandleRole.BOTTOM_RIGHT,
        }
    )

    OPPOSITE: ClassVar[dict[HandleRole, HandleRole]] = {
        HandleRole.TOP_LEFT: HandleRole.BOTTOM_RIGHT,
        HandleRole.TOP: HandleRole.BOTTOM,
        HandleRole.TOP_RIGHT: HandleRole.BOTTOM_LEFT,
        HandleRole.RIGHT: HandleRole.LEFT,
        HandleRole.BOTTOM_RIGHT: HandleRole.TOP_LEFT,
        HandleRole.BOTTOM: HandleRole.TOP,
        HandleRole.BOTTOM_LEFT: HandleRole.TOP_RIGHT,
        HandleRole.LEFT: HandleRole.RIGHT,
    }

    @staticmethod
    def square_from(anchor: Point, point: Point) -> Rect:
        """Return the square cornered at ``anchor`` extending toward ``point``."""
        size = max(abs(point.x - anchor.x), abs(point.y - anchor.y))
        x = anchor.x - size if point.x < anchor.x else anchor.x
        y = anchor.y - size if point.y < anchor.y else anchor.y
        return Rect(x, y, size, size)

    @staticmethod
    def map_turned(rect: Rect, angle: float, transform: Affine) -> tuple[Rect, float]:
        """Return the box and angle of ``rect``, turned by ``angle``, once mapped.

        A quarter turn swaps the sides and keeps the angle, so a label inside
        reads the same way up. Stretching a turned box would skew it; it stays a
        box with the sides' new lengths and the top edge's new direction.
        """
        if angle == 0:
            return transform.map_rect(rect), 0.0
        top, side = math.radians(angle), math.radians(angle + 90)
        along = transform.map_vector(Point(math.cos(top), math.sin(top)))
        down = transform.map_vector(Point(math.cos(side), math.sin(side)))
        width = rect.width * math.hypot(along.x, along.y)
        height = rect.height * math.hypot(down.x, down.y)
        direction = math.degrees(math.atan2(along.y, along.x))
        if abs(transform.b) > abs(transform.a):
            width, height = height, width
            direction += 90
        kept = transform.keep_angle(angle)
        # Of the two ways a box can face along one direction, the nearer one
        turned = kept + math.remainder(direction - kept, 180)
        center = transform.map(rect.center)
        return (
            Rect(center.x - width / 2, center.y - height / 2, width, height),
            Turnable.normalized(turned),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Turnable(Annotation):
    """An annotation that can be turned to any angle.

    Its geometry is kept upright; ``angle`` turns it, in degrees clockwise,
    about the center of ``frame``. Subclasses describe only the upright shape,
    and the renderer turns the painter before drawing it.
    """

    angle: float = 0.0

    @property
    @abstractmethod
    def frame(self) -> Rect:
        """Return the upright box whose center the annotation turns about."""

    @property
    @abstractmethod
    def upright_bounds(self) -> Rect:
        """Return the bounds before turning: the stroke included, not a shadow."""

    @abstractmethod
    def hits_upright(self, point: Point, tolerance: float) -> bool:
        """Return True if ``point`` is on the annotation before turning."""

    @abstractmethod
    def upright_handles(self) -> dict[HandleRole, Point]:
        """Return the handle positions before turning."""

    @abstractmethod
    def resized_upright(
        self, role: HandleRole, point: Point, *, constrain: bool
    ) -> Self:
        """Return a copy with ``role`` dragged to ``point``, both before turning.

        ``constrain`` keeps the proportions.
        """

    @staticmethod
    def normalized(angle: float) -> float:
        """Return ``angle`` within half a turn either way, to a tenth of a degree.

        Raises:
            ValueError: If ``angle`` is not a finite number.
        """
        if not math.isfinite(angle):
            msg = f"An angle must be finite, got {angle}"
            raise ValueError(msg)
        turned = round(math.remainder(angle, 360), 1)
        return HALF_TURN if turned == -HALF_TURN else turned + 0.0  # Never -0.0

    def with_angle(self, angle: float) -> Self:
        """Return a copy turned to ``angle`` degrees clockwise from upright."""
        return replace(self, angle=self.normalized(angle))

    def turned(self, point: Point) -> Point:
        """Return where ``point`` of the upright shape is once turned."""
        if self.angle == 0:
            return point
        return point.turned_about(self.frame.center, self.angle)

    def to_upright(self, point: Point) -> Point:
        """Return the point of the upright shape that is shown at ``point``."""
        if self.angle == 0:
            return point
        return point.turned_about(self.frame.center, -self.angle)

    @override
    @property
    def bounds(self) -> Rect:
        """Return the turned shape's bounds."""
        return self.turned_bounds()

    def turned_bounds(self) -> Rect:
        """Return the bounds of ``upright_bounds`` once turned."""
        area = self.upright_bounds
        if self.angle == 0:
            return area
        return Rect.bounding([self.turned(p) for p in area.corners])

    @override
    def hit_test(self, point: Point, tolerance: float) -> bool:
        """Return True if ``point`` is on the turned shape."""
        return self.hits_upright(self.to_upright(point), tolerance)

    @override
    def handles(self) -> dict[HandleRole, Point]:
        """Return the handle positions on the turned shape."""
        return {r: self.turned(p) for r, p in self.upright_handles().items()}

    @override
    def with_handle_moved(
        self, role: HandleRole, point: Point, *, constrain: bool
    ) -> Self:
        """Return a copy resized along its own sides."""
        resized = self.resized_upright(
            role, self.to_upright(point), constrain=constrain
        )
        return resized.settled(self)

    def settled(self, before: Turnable) -> Self:
        """Return this changed copy of ``before`` without the jump in place.

        A new size moves the center everything turns about. Shifting the shape
        to match keeps each part that did not change where it was shown.
        """
        center = self.frame.center
        drift = before.turned(center) - center
        return self if drift == Point(0, 0) else self.translated(drift)


# Box-shaped annotations


@dataclass(frozen=True, slots=True, kw_only=True)
class BoxAnnotation(Turnable):
    """An annotation defined by a rectangle."""

    rect: Rect

    @override
    @property
    def frame(self) -> Rect:
        """Return the rectangle."""
        return self.rect

    @override
    @property
    def upright_bounds(self) -> Rect:
        """Return the rectangle grown by half the stroke."""
        return self.rect.adjusted(self.style.width / 2)

    @override
    def hits_upright(self, point: Point, tolerance: float) -> bool:
        """Return True inside the area (box annotations are solid targets)."""
        return self.rect.adjusted(tolerance).contains(point)

    @override
    def translated(self, delta: Point) -> Self:
        """Return a copy moved by ``delta``."""
        return replace(self, rect=self.rect.translated(delta))

    @override
    def mapped(self, transform: Affine) -> Self:
        """Return a copy with the rectangle and its angle mapped."""
        rect, angle = Geometry.map_turned(self.rect, self.angle, transform)
        return replace(self, rect=rect, angle=angle)

    @override
    def upright_handles(self) -> dict[HandleRole, Point]:
        """Return the eight box handles."""
        return Geometry.box_handles(self.rect)

    @override
    def resized_upright(
        self, role: HandleRole, point: Point, *, constrain: bool
    ) -> Self:
        """Return a copy resized from ``role``."""
        return replace(
            self, rect=Geometry.resize_box(self.rect, role, point, constrain=constrain)
        )

    def with_rect(self, rect: Rect) -> Self:
        """Return a copy occupying ``rect``."""
        return replace(self, rect=rect)

    @override
    def geometry_json(self) -> JsonObject:
        """Return the rectangle as JSON."""
        r = self.rect
        return {"rect": [r.x, r.y, r.width, r.height]}


@dataclass(frozen=True, slots=True, kw_only=True)
class LabeledBox(BoxAnnotation):
    """A box that can hold centered text, so it works as a label.

    ``spans`` make parts of the text bold, italic, or underlined.
    """

    text: str = ""
    spans: tuple[TextSpan, ...] = ()

    def __post_init__(self) -> None:
        """Keep spans inside the text and reduced to their effect."""
        _normalize_spans(self)

    @property
    def is_solid(self) -> bool:
        """True when clicking inside should select it (filled or labeled)."""
        return not self.style.fill.is_transparent or bool(self.text)

    def with_text(self, text: str, spans: tuple[TextSpan, ...] = ()) -> Self:
        """Return a copy showing ``text`` formatted by ``spans``."""
        return replace(self, text=text, spans=spans)

    @override
    def with_style(self, style: Style) -> Self:
        """Return a copy drawn with ``style``; whole-text formats reset spans."""
        return replace(self, style=style, spans=_restyled(self, style))

    @override
    def geometry_json(self) -> JsonObject:
        """Return the rectangle, text, and its formatted spans as JSON."""
        r = self.rect
        return {
            "rect": [r.x, r.y, r.width, r.height],
            "text": self.text,
            **_spans_json(self.spans),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class RectangleShape(LabeledBox):
    """A rectangle outline with optional fill and label text."""

    kind: ClassVar[AnnotationKind] = AnnotationKind.RECTANGLE

    @override
    @property
    def bounds(self) -> Rect:
        """Return the turned rectangle's bounds grown by its shadow."""
        return self.style.shadowed(self.turned_bounds())

    @override
    def hits_upright(self, point: Point, tolerance: float) -> bool:
        """Return True on the outline, or anywhere inside when solid."""
        grow = self.style.width / 2 + tolerance
        if not self.rect.adjusted(grow).contains(point):
            return False
        if self.is_solid:
            return True
        return not self.rect.adjusted(-grow).contains(point)


@dataclass(frozen=True, slots=True, kw_only=True)
class EllipseShape(LabeledBox):
    """An ellipse inscribed in its rectangle, with optional label text."""

    kind: ClassVar[AnnotationKind] = AnnotationKind.ELLIPSE

    @override
    def hits_upright(self, point: Point, tolerance: float) -> bool:
        """Return True on the outline, or anywhere inside when solid."""
        grow = self.style.width / 2 + tolerance
        outer = self._normalized_distance(point, grow)
        if outer > 1:
            return False
        if self.is_solid:
            return True
        return self._normalized_distance(point, -grow) >= 1

    def _normalized_distance(self, point: Point, grow: float) -> float:
        """Return the ellipse equation value at ``point`` with radii grown."""
        c = self.rect.center
        rx = self.rect.width / 2 + grow
        ry = self.rect.height / 2 + grow
        if rx <= 0 or ry <= 0:
            return math.inf
        return ((point.x - c.x) / rx) ** 2 + ((point.y - c.y) / ry) ** 2


@dataclass(frozen=True, slots=True, kw_only=True)
class HighlightShape(BoxAnnotation):
    """A translucent marker rectangle multiplied onto the image."""

    kind: ClassVar[AnnotationKind] = AnnotationKind.HIGHLIGHT

    @override
    @property
    def upright_bounds(self) -> Rect:
        """Return the rectangle (highlights have no stroke)."""
        return self.rect


@dataclass(frozen=True, slots=True, kw_only=True)
class ObfuscateShape(BoxAnnotation):
    """A region pixelated from the image beneath it; ``style.width`` is block size."""

    kind: ClassVar[AnnotationKind] = AnnotationKind.OBFUSCATE

    @override
    @property
    def upright_bounds(self) -> Rect:
        """Return the rectangle (obfuscation has no stroke)."""
        return self.rect

    @property
    def block_size(self) -> int:
        """Return the pixelation block size in image pixels."""
        return max(2, round(self.style.width))


@dataclass(frozen=True, slots=True, kw_only=True)
class EmojiMark(BoxAnnotation):
    """An emoji, drawn as large as its rectangle allows."""

    kind: ClassVar[AnnotationKind] = AnnotationKind.EMOJI
    emoji: str

    def __post_init__(self) -> None:
        """Require an emoji."""
        if not self.accepts(self.emoji):
            msg = f"Expected one emoji, got {self.emoji!r}"
            raise ValueError(msg)

    @staticmethod
    def accepts(text: str) -> bool:
        """Return True if ``text`` is one emoji, joined ones such as families too."""
        return len(text) <= MAX_EMOJI_LENGTH and (
            _KEYCAP_OR_FLAG.fullmatch(text) is not None
            or all(
                _EMOJI_PART.fullmatch(part) is not None
                and (unicodedata.category(part[0]) in _SYMBOLS or part[0] in _ODD_ONES)
                for part in text.split("\u200d")
            )
        )

    @override
    @property
    def upright_bounds(self) -> Rect:
        """Return the rectangle (emojis have no stroke)."""
        return self.rect

    @override
    def mapped(self, transform: Affine) -> Self:
        """Return a copy centered on the mapped center, never stretched.

        Like text it keeps its own angle, and leans the other way in a mirror.
        """
        center = transform.map(self.rect.center)
        width = self.rect.width * transform.scale
        height = self.rect.height * transform.scale
        rect = Rect(center.x - width / 2, center.y - height / 2, width, height)
        return replace(self, rect=rect, angle=transform.keep_angle(self.angle))

    @override
    def upright_handles(self) -> dict[HandleRole, Point]:
        """Return the four corner handles."""
        return {
            role: pos
            for role, pos in Geometry.box_handles(self.rect).items()
            if role in Geometry.CORNERS
        }

    @override
    def resized_upright(
        self, role: HandleRole, point: Point, *, constrain: bool
    ) -> Self:
        """Return a copy resized in proportion, the opposite corner staying put."""
        del constrain
        rect = Geometry.resize_box(self.rect, role, point, constrain=True)
        if min(rect.width, rect.height) < MIN_EMOJI_SIZE:
            return self
        return replace(self, rect=rect)

    def with_emoji(self, emoji: str) -> Self:
        """Return a copy showing ``emoji``."""
        return replace(self, emoji=emoji)

    @override
    def geometry_json(self) -> JsonObject:
        """Return the rectangle and the emoji as JSON."""
        r = self.rect
        return {"rect": [r.x, r.y, r.width, r.height], "emoji": self.emoji}


# Line-shaped annotations


@dataclass(frozen=True, slots=True, kw_only=True)
class LineShape(Annotation):
    """A straight line segment."""

    kind: ClassVar[AnnotationKind] = AnnotationKind.LINE
    start: Point
    end: Point

    @override
    @property
    def bounds(self) -> Rect:
        """Return the segment bounds grown by the stroke."""
        return Rect.bounding([self.start, self.end]).adjusted(self.style.width)

    @override
    def hit_test(self, point: Point, tolerance: float) -> bool:
        """Return True within half the stroke plus ``tolerance`` of the segment."""
        reach = self.style.width / 2 + tolerance
        return Geometry.distance_to_segment(point, self.start, self.end) <= reach

    @override
    def translated(self, delta: Point) -> Self:
        """Return a copy moved by ``delta``."""
        return replace(self, start=self.start + delta, end=self.end + delta)

    @override
    def mapped(self, transform: Affine) -> Self:
        """Return a copy with both endpoints mapped."""
        return replace(
            self, start=transform.map(self.start), end=transform.map(self.end)
        )

    @override
    def handles(self) -> dict[HandleRole, Point]:
        """Return the two endpoint handles."""
        return {HandleRole.START: self.start, HandleRole.END: self.end}

    @override
    def with_handle_moved(
        self, role: HandleRole, point: Point, *, constrain: bool
    ) -> Self:
        """Return a copy with one endpoint moved, snapping to 45° if constrained."""
        if role is HandleRole.START:
            moved = point.snapped_to_45(self.end) if constrain else point
            return replace(self, start=moved)
        if role is HandleRole.END:
            moved = point.snapped_to_45(self.start) if constrain else point
            return replace(self, end=moved)
        return self

    @override
    def geometry_json(self) -> JsonObject:
        """Return the endpoints as JSON."""
        return {"start": [self.start.x, self.start.y], "end": [self.end.x, self.end.y]}


@dataclass(frozen=True, slots=True, kw_only=True)
class ArrowShape(LineShape):
    """A line with a pointed head at ``end``."""

    kind: ClassVar[AnnotationKind] = AnnotationKind.ARROW

    @property
    def head_length(self) -> float:
        """Return the arrowhead length, proportional to the stroke width."""
        return max(10.0, self.style.width * 4)

    @override
    @property
    def bounds(self) -> Rect:
        """Return the segment bounds grown to include the head."""
        return Rect.bounding([self.start, self.end]).adjusted(self.head_length)

    def head_polygon(self) -> tuple[Point, Point, Point]:
        """Return the head triangle: tip, then the two base corners."""
        angle = math.atan2(self.end.y - self.start.y, self.end.x - self.start.x)
        length = self.head_length
        half_width = length * 0.45
        base = Point(
            self.end.x - length * math.cos(angle), self.end.y - length * math.sin(angle)
        )
        normal = Point(-math.sin(angle) * half_width, math.cos(angle) * half_width)
        return (self.end, base + normal, base - normal)

    def shaft_end(self) -> Point:
        """Return where the shaft stops so it never covers the tip."""
        _, left, right = self.head_polygon()
        return Point((left.x + right.x) / 2, (left.y + right.y) / 2)


@dataclass(frozen=True, slots=True, kw_only=True)
class FreehandShape(Turnable):
    """A smooth pen stroke through a sequence of points."""

    kind: ClassVar[AnnotationKind] = AnnotationKind.FREEHAND
    points: tuple[Point, ...]

    def __post_init__(self) -> None:
        """Require at least one point."""
        if not self.points:
            msg = "A freehand stroke needs at least one point"
            raise ValueError(msg)

    @override
    @property
    def frame(self) -> Rect:
        """Return the box around the points."""
        return Rect.bounding(list(self.points))

    @override
    @property
    def upright_bounds(self) -> Rect:
        """Return the point bounds grown by the stroke."""
        return self.frame.adjusted(self.style.width)

    @override
    def hits_upright(self, point: Point, tolerance: float) -> bool:
        """Return True within reach of any segment."""
        reach = self.style.width / 2 + tolerance
        if len(self.points) == 1:
            return point.distance_to(self.points[0]) <= reach
        return any(
            Geometry.distance_to_segment(point, a, b) <= reach
            for a, b in zip(self.points, self.points[1:], strict=False)
        )

    @override
    def translated(self, delta: Point) -> Self:
        """Return a copy moved by ``delta``."""
        return replace(self, points=tuple(p + delta for p in self.points))

    @override
    def mapped(self, transform: Affine) -> Self:
        """Return a copy with every point mapped from where it is shown."""
        center = self.frame.center  # Once: it takes a pass over every point
        points = tuple(
            transform.map(p.turned_about(center, self.angle) if self.angle else p)
            for p in self.points
        )
        return replace(self, points=points, angle=0.0)

    @override
    def upright_handles(self) -> dict[HandleRole, Point]:
        """Return no handles; freehand strokes only move and turn."""
        return {}

    @override
    def resized_upright(
        self, role: HandleRole, point: Point, *, constrain: bool
    ) -> Self:
        """Return self; freehand strokes have no handles."""
        del role, point, constrain
        return self

    @override
    def geometry_json(self) -> JsonObject:
        """Return the points as JSON."""
        return {"points": [[p.x, p.y] for p in self.points]}


@dataclass(frozen=True, slots=True, kw_only=True)
class BrushHighlight(FreehandShape):
    """A translucent marker stroke multiplied onto the image.

    Its color is ``style.fill``, as for the box highlight.
    """

    kind: ClassVar[AnnotationKind] = AnnotationKind.BRUSH_HIGHLIGHT


# Text-bearing annotations


def _normalize_spans(annotation: LabeledBox | TextNote) -> None:
    """Store ``annotation``'s spans clipped to its text and reduced."""
    spans = RichText.normalized(
        annotation.spans, len(annotation.text), annotation.style
    )
    if spans != annotation.spans:
        object.__setattr__(annotation, "spans", spans)


def _restyled(annotation: LabeledBox | TextNote, style: Style) -> tuple[TextSpan, ...]:
    """Return the spans under ``style``, reset where it formats all the text."""
    return RichText.restyled(
        annotation.spans, len(annotation.text), annotation.style, style
    )


def _spans_json(spans: tuple[TextSpan, ...]) -> JsonObject:
    """Return ``{"spans": [...]}``, or nothing when the text has no spans."""
    if not spans:
        return {}
    encoded: list[JsonValue] = []
    for span in spans:
        item: JsonObject = {"start": span.start, "end": span.end}
        for attr in ("bold", "italic", "underline"):
            value = getattr(span, attr)
            if value is not None:
                item[attr] = value
        encoded.append(item)
    return {"spans": encoded}


@dataclass(frozen=True, slots=True, kw_only=True)
class TextNote(Turnable):
    """Text in a box.

    When ``auto_fit`` is set the renderer sizes ``rect`` to the text whenever
    the text or style changes; otherwise the box keeps its size and the text
    wraps and aligns inside it.
    """

    kind: ClassVar[AnnotationKind] = AnnotationKind.TEXT
    rect: Rect
    text: str
    auto_fit: bool = True
    spans: tuple[TextSpan, ...] = ()

    def __post_init__(self) -> None:
        """Keep spans inside the text and reduced to their effect."""
        _normalize_spans(self)

    @property
    def has_outline(self) -> bool:
        """True when the box border is drawn."""
        return not self.style.outline.is_transparent

    @override
    @property
    def frame(self) -> Rect:
        """Return the text box."""
        return self.rect

    @override
    @property
    def bounds(self) -> Rect:
        """Return the turned text box's bounds grown by its shadow."""
        return self.style.shadowed(self.turned_bounds())

    @override
    @property
    def upright_bounds(self) -> Rect:
        """Return the drawn box: the rectangle plus the outer half of the outline."""
        if self.has_outline:
            return self.rect.adjusted(self.style.width / 2)
        return self.rect

    @override
    def hits_upright(self, point: Point, tolerance: float) -> bool:
        """Return True anywhere in the text box (not its shadow)."""
        return self.upright_bounds.adjusted(tolerance).contains(point)

    @override
    def translated(self, delta: Point) -> Self:
        """Return a copy moved by ``delta``."""
        return replace(self, rect=self.rect.translated(delta))

    @override
    def mapped(self, transform: Affine) -> Self:
        """Return a copy centered on the mapped center; text keeps its own angle.

        Upright text then stays upright, and a mirror image leans the other way.
        """
        center = transform.map(self.rect.center)
        width = self.rect.width * transform.scale
        height = self.rect.height * transform.scale
        rect = Rect(center.x - width / 2, center.y - height / 2, width, height)
        return replace(self, rect=rect, angle=transform.keep_angle(self.angle))

    @override
    def upright_handles(self) -> dict[HandleRole, Point]:
        """Return the eight box handles; resizing fixes the box size."""
        return Geometry.box_handles(self.rect)

    @override
    def resized_upright(
        self, role: HandleRole, point: Point, *, constrain: bool
    ) -> Self:
        """Return a fixed-size copy resized from ``role``."""
        rect = Geometry.resize_box(self.rect, role, point, constrain=constrain)
        return replace(self, rect=rect, auto_fit=False)

    def with_text(
        self, text: str, rect: Rect, spans: tuple[TextSpan, ...] = ()
    ) -> Self:
        """Return a copy with new text, its formatted spans, and its box."""
        return replace(self, text=text, rect=rect, spans=spans)

    @override
    def with_style(self, style: Style) -> Self:
        """Return a copy drawn with ``style``; whole-text formats reset spans."""
        return replace(self, style=style, spans=_restyled(self, style))

    def fitted(self, width: float, height: float) -> Self:
        """Return an auto-fit copy sized ``width`` x ``height`` at the same corner."""
        rect = Rect(self.rect.x, self.rect.y, width, height)
        return replace(self, rect=rect, auto_fit=True).settled(self)

    def with_auto_fit(self, *, on: bool) -> Self:
        """Return a copy that follows its text's size (``on``) or keeps its own."""
        return replace(self, auto_fit=on)

    @override
    def geometry_json(self) -> JsonObject:
        """Return the box, text, and sizing mode as JSON."""
        r = self.rect
        return {
            "rect": [r.x, r.y, r.width, r.height],
            "text": self.text,
            "auto_fit": self.auto_fit,
            **_spans_json(self.spans),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class CounterMarker(Turnable):
    """A filled circle with a centered label; fill is the circle, stroke the label."""

    kind: ClassVar[AnnotationKind] = AnnotationKind.COUNTER
    center: Point
    radius: float
    label: str

    @property
    def drawn_radius(self) -> float:
        """Return the radius to draw: scaling down never hides the number."""
        return max(MIN_DRAWN_COUNTER_RADIUS, self.radius)

    @property
    def rect(self) -> Rect:
        """Return the square around the circle as drawn."""
        r = self.drawn_radius
        return Rect(self.center.x - r, self.center.y - r, 2 * r, 2 * r)

    @override
    @property
    def frame(self) -> Rect:
        """Return the square around the circle."""
        return self.rect

    @override
    @property
    def upright_bounds(self) -> Rect:
        """Return the circle's bounding square."""
        return self.rect

    @override
    def hits_upright(self, point: Point, tolerance: float) -> bool:
        """Return True inside the circle."""
        return point.distance_to(self.center) <= self.drawn_radius + tolerance

    @override
    def translated(self, delta: Point) -> Self:
        """Return a copy moved by ``delta``."""
        return replace(self, center=self.center + delta)

    @override
    def mapped(self, transform: Affine) -> Self:
        """Return a copy with the center mapped and the radius scaled."""
        return replace(
            self,
            center=transform.map(self.center),
            radius=self.radius * transform.scale,
            angle=transform.keep_angle(self.angle),
        )

    @override
    def upright_handles(self) -> dict[HandleRole, Point]:
        """Return the four corner handles."""
        return {
            role: pos
            for role, pos in Geometry.box_handles(self.rect).items()
            if role in Geometry.CORNERS
        }

    @override
    def resized_upright(
        self, role: HandleRole, point: Point, *, constrain: bool
    ) -> Self:
        """Return a copy resized uniformly, keeping the center fixed."""
        del role, constrain
        reach = max(abs(point.x - self.center.x), abs(point.y - self.center.y))
        return self._sized(max(MIN_COUNTER_RADIUS, round(reach)))

    @override
    def with_style(self, style: Style) -> Self:
        """Return a copy drawn with ``style``; a new font size sets the radius."""
        resized = style.font_size != self.style.font_size
        styled = replace(self, style=style)
        return styled._sized(style.font_size) if resized else styled

    def _sized(self, size: int) -> Self:
        """Return a copy of font size ``size``, which is also the radius.

        One font size then always looks the same, however a counter got it.
        """
        style = replace(self.style, font_size=size)
        return replace(self, style=style, radius=float(size))

    def with_label(self, label: str) -> Self:
        """Return a copy showing ``label``."""
        return replace(self, label=label)

    @override
    def geometry_json(self) -> JsonObject:
        """Return center, radius, and label as JSON."""
        return {
            "center": [self.center.x, self.center.y],
            "radius": self.radius,
            "label": self.label,
        }
