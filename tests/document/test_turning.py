"""Test annotations turned to any angle: geometry, resizing, and image changes."""

from __future__ import annotations

from dataclasses import replace

import pytest

from verdiclip.document.annotations import (
    BoxAnnotation,
    CounterMarker,
    FreehandShape,
    Geometry,
    HandleRole,
    HighlightShape,
    LineShape,
    RectangleShape,
    TextNote,
    Turnable,
)
from verdiclip.document.codec import AnnotationCodec
from verdiclip.document.style import RED, Style
from verdiclip.exceptions import CodecError
from verdiclip.geometry import Affine, Point, Rect

QUARTER_RIGHT = Affine(0, -1, 100, 1, 0, 0)  # A 200x100 image turned right
MIRROR = Affine(-1, 0, 200, 0, 1, 0)


def near(point: Point, expected: Point) -> bool:
    """Return True if two points match but for rounding."""
    return point.distance_to(expected) < 1e-6


class TestTurned:
    """Where a turned annotation is and what hits it."""

    def test_quarter_turn_swaps_the_bounds(self) -> None:
        """A bar turned a quarter stands upright about the same center."""
        bar = HighlightShape(rect=Rect(0, 40, 100, 20)).with_angle(90)

        assert near(bar.bounds.top_left, Point(40, 0))
        assert near(bar.bounds.bottom_right, Point(60, 100))
        assert bar.hit_test(Point(50, 5), 0)
        assert not bar.hit_test(Point(5, 50), 0)

    def test_positive_is_clockwise(self) -> None:
        """The top handle of a shape turned 90 degrees points right."""
        bar = HighlightShape(rect=Rect(0, 40, 100, 20)).with_angle(90)

        assert near(bar.handles()[HandleRole.TOP], Point(60, 50))
        assert near(bar.to_upright(Point(60, 50)), Point(50, 40))

    @pytest.mark.parametrize(
        ("angle", "stored"),
        [(0, 0), (190, -170), (-180, 180), (540, 180), (12.34, 12.3), (-360, 0)],
    )
    def test_angles_are_normalized(self, angle: float, stored: float) -> None:
        """Angles stay within half a turn, to a tenth of a degree."""
        assert BoxAnnotation(rect=Rect(0, 0, 9, 9)).with_angle(angle).angle == stored

    def test_shadow_falls_down_and_right_of_the_turned_box(self) -> None:
        """The shadow is added to the turned bounds, not turned with them."""
        style = Style(shadow=True, width=2)
        for box in (
            RectangleShape(rect=Rect(0, 40, 100, 20), style=style),
            TextNote(rect=Rect(0, 40, 100, 20), text="t", style=style),
        ):
            plain = replace(box, style=Style(width=2)).with_angle(90).bounds
            shadowed = box.with_angle(90).bounds

            assert near(shadowed.top_left, plain.top_left)
            assert near(shadowed.bottom_right, plain.bottom_right + Point(8, 8))


class TestResizeTurned:
    """Resizing along the annotation's own sides."""

    @pytest.mark.parametrize("constrain", [False, True])
    @pytest.mark.parametrize("role", list(Geometry.OPPOSITE))
    def test_opposite_side_stays_where_it_is_shown(
        self, role: HandleRole, *, constrain: bool
    ) -> None:
        """Dragging a handle outward leaves the opposite one in place."""
        box = HighlightShape(rect=Rect(10, 20, 40, 30)).with_angle(30)
        grabbed = box.handles()[role]
        to = grabbed + (grabbed - box.frame.center)

        resized = box.with_handle_moved(role, to, constrain=constrain)

        opposite = Geometry.OPPOSITE[role]
        assert near(resized.handles()[opposite], box.handles()[opposite])
        assert near(resized.handles()[role], to)
        assert resized.angle == 30
        if constrain:
            ratio = resized.rect.width / resized.rect.height
            assert ratio == pytest.approx(4 / 3)

    def test_proportions_past_the_opposite_corner(self) -> None:
        """Dragging across the anchor puts the box on the other side of it."""
        rect = Rect(10, 20, 40, 30)

        resized = Geometry.resize_box(
            rect, HandleRole.BOTTOM_RIGHT, Point(-70, 10), constrain=True
        )

        assert near(resized.bottom_right, Point(10, 20))
        assert (resized.width, resized.height) == pytest.approx((80, 60))

    def test_empty_box_has_no_proportions_to_keep(self) -> None:
        """A box without an area resizes freely even when constrained."""
        resized = Geometry.resize_box(
            Rect(5, 5, 0, 10), HandleRole.BOTTOM_RIGHT, Point(25, 9), constrain=True
        )

        assert resized == Rect(5, 5, 20, 4)

    def test_fitted_text_keeps_its_shown_corner(self) -> None:
        """Turned text that grows stays anchored at its top-left corner."""
        note = TextNote(rect=Rect(10, 20, 40, 30), text="t").with_angle(50)

        grown = note.fitted(90, 60)

        assert near(
            grown.handles()[HandleRole.TOP_LEFT], note.handles()[HandleRole.TOP_LEFT]
        )
        assert (grown.rect.width, grown.rect.height) == pytest.approx((90, 60))


class TestMapTurned:
    """Turned annotations when the whole image turns, mirrors, or scales."""

    @pytest.mark.parametrize(
        "transform", [QUARTER_RIGHT, Affine(0, 1, 0, -1, 0, 200), MIRROR]
    )
    @pytest.mark.parametrize("angle", [30, -75, 100])
    def test_box_covers_the_same_pixels(self, transform: Affine, angle: float) -> None:
        """The box's corners land where the image's pixels under them land."""
        box = HighlightShape(rect=Rect(10, 20, 40, 30)).with_angle(angle)

        mapped = box.transformed(transform)

        expected = [transform.map(box.turned(p)) for p in box.rect.corners]
        for corner in mapped.rect.corners:
            shown = mapped.turned(corner)
            assert min(shown.distance_to(p) for p in expected) < 1e-6

    @pytest.mark.parametrize(
        ("transform", "angle"), [(QUARTER_RIGHT, 30), (MIRROR, -30)]
    )
    def test_text_never_ends_upside_down(self, transform: Affine, angle: float) -> None:
        """Text keeps its angle when the image turns, and leans back mirrored."""
        rect = Rect(10, 20, 40, 30)
        marks: list[Turnable] = [
            TextNote(rect=rect, text="t"),
            CounterMarker(center=Point(30, 35), radius=10, label="1"),
            RectangleShape(rect=rect, text="t"),
        ]

        for mark in marks:
            mapped = mark.with_angle(30).transformed(transform)

            assert mapped.angle == angle
            assert near(mapped.frame.center, transform.map(Point(30, 35)))

    def test_stretching_scales_the_sides_it_runs_along(self) -> None:
        """A box turned a quarter grows taller when the image is widened."""
        box = HighlightShape(rect=Rect(10, 20, 40, 30)).with_angle(90)

        mapped = box.transformed(Affine(2, 0, 0, 0, 1, 0))

        assert (mapped.rect.width, mapped.rect.height) == pytest.approx((40, 60))
        assert mapped.angle == 90

    def test_stroke_is_mapped_from_where_it_is_shown(self) -> None:
        """A turned freehand stroke follows the image point by point."""
        stroke = FreehandShape(points=(Point(0, 0), Point(10, 0))).with_angle(90)

        mapped = stroke.transformed(Affine(2, 0, 0, 0, 1, 0))

        assert mapped.angle == 0
        assert near(mapped.points[0], Point(10, -5))
        assert near(mapped.points[1], Point(10, 5))

    def test_long_stroke_is_measured_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Mapping a long turned stroke doesn't rescan it for every point."""
        stroke = FreehandShape(points=tuple(Point(i, i) for i in range(50)))
        scans = []
        bounding = Rect.bounding

        def counted(points: list[Point]) -> Rect:
            scans.append(len(points))
            return bounding(points)

        monkeypatch.setattr(Rect, "bounding", counted)

        stroke.with_angle(30).mapped(QUARTER_RIGHT)

        assert len(scans) == 1


class TestTurnedCodec:
    """The angle in the clipboard and automation format."""

    def test_round_trip(self) -> None:
        """A turned annotation survives; a level one has no angle field."""
        codec = AnnotationCodec()
        box = HighlightShape(rect=Rect(1, 2, 3, 4), style=Style(fill=RED))

        assert "angle" not in codec.encode(box)
        assert codec.decode(codec.encode(box.with_angle(33.5))) == box.with_angle(33.5)

    def test_rejects_an_endless_angle(self) -> None:
        """An infinite angle is malformed data, not a crash."""
        codec = AnnotationCodec()
        data = codec.encode(HighlightShape(rect=Rect(1, 2, 3, 4)))

        with pytest.raises(CodecError, match="finite"):
            codec.decode(data | {"angle": float("inf")})

    def test_lines_ignore_it(self) -> None:
        """A line's direction is its ends; an angle adds nothing."""
        codec = AnnotationCodec()
        line = LineShape(start=Point(0, 0), end=Point(5, 5))

        assert codec.decode(codec.encode(line) | {"angle": 45}) == line
