"""Test the grip that turns annotations, through the tools that offer it."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from verdiclip.document.annotations import (
    Annotation,
    HandleRole,
    HighlightShape,
    LineShape,
    RectangleShape,
)
from verdiclip.document.commands import AddAnnotations
from verdiclip.editor.rotation_grip import GRIP_GAP_PX, GripPlace, GripSide
from verdiclip.editor.session import EditorSession
from verdiclip.editor.tools import (
    CounterTool,
    CursorKind,
    HandleDrag,
    Pointer,
    SelectTool,
)
from verdiclip.geometry import Point, Rect

BOX = Rect(100, 100, 80, 40)
GRIP = Point(140, 100 - GRIP_GAP_PX)


def selected(session: EditorSession, mark: Annotation) -> Annotation:
    """Add ``mark``, select it, and return it."""
    session.history.execute(AddAnnotations([mark], "Add"))
    session.selection.set([mark.id])
    return mark


def angle_of(session: EditorSession, mark: Annotation) -> float:
    """Return the current angle of ``mark``."""
    found = session.document.find(mark.id)
    assert isinstance(found, HighlightShape)
    return found.angle


class TestTurnGesture:
    """Dragging the grip."""

    @pytest.mark.parametrize(
        ("to", "shift", "touch", "expected"),
        [
            (Point(240, 120), False, False, 90),
            (Point(140, 300), False, False, 180),
            (Point(40, 120), False, False, -90),
            (Point(240, 124), False, False, 92.3),
            (Point(240, 124), True, False, 90),
            (Point(240, 124), False, True, 90),
            (Point(240, 20), True, False, 45),
            (Point(240, 20), False, True, 45),
        ],
    )
    def test_follows_the_pointer(
        self,
        session: EditorSession,
        to: Point,
        expected: float,
        *,
        shift: bool,
        touch: bool,
    ) -> None:
        """The mark turns with the pointer, in one undo step."""
        mark = selected(session, HighlightShape(rect=BOX))
        tool = SelectTool(session, Mock())

        tool.press(Pointer(GRIP, touch=touch))
        tool.move(Pointer(Point(150, 70), touch=touch))
        tool.move(Pointer(to, shift=shift, touch=touch))
        tool.release(Pointer(to, touch=touch))

        assert angle_of(session, mark) == expected
        assert session.history.undo_text == "Rotate"
        session.history.undo()
        assert angle_of(session, mark) == 0

    def test_grabbing_off_center_does_not_jump(self, session: EditorSession) -> None:
        """Pressing beside the grip's middle turns nothing until the pointer moves."""
        mark = selected(session, HighlightShape(rect=BOX))
        tool = SelectTool(session, Mock())
        beside = GRIP + Point(6, 0)

        tool.press(Pointer(beside))
        tool.move(Pointer(beside))

        assert angle_of(session, mark) == 0
        assert tool.handles.turning is not None
        tool.release(Pointer(beside))
        assert tool.handles.turning is None

    def test_turned_mark_resizes_along_its_sides(self, session: EditorSession) -> None:
        """After turning, a corner drag still holds the opposite corner."""
        box = HighlightShape(rect=BOX).with_angle(90)
        selected(session, box)
        drag = HandleDrag(session)
        corner = box.handles()[HandleRole.TOP_LEFT]

        assert drag.begin(Pointer(corner))
        drag.update(Pointer(corner + Point(20, -10)))

        found = session.document.find(box.id)
        assert isinstance(found, HighlightShape)
        assert (found.rect.width, found.rect.height) == pytest.approx((90, 60))

    def test_double_click_finds_the_turned_inside(self, session: EditorSession) -> None:
        """A hollow box takes a label where it is shown, not where it was level."""
        box = RectangleShape(rect=Rect(100, 100, 100, 20)).with_angle(90)
        selected(session, box)
        host = Mock()
        tool = SelectTool(session, host)

        assert not tool.edit_in_place(Pointer(Point(110, 110)))
        assert tool.edit_in_place(Pointer(Point(150, 75)))
        host.edit_box_text.assert_called_once_with(box)


class TestGripOffer:
    """Who gets a grip, and where."""

    def test_lines_have_none(self, session: EditorSession) -> None:
        """Lines turn by their ends."""
        selected(session, LineShape(start=Point(100, 100), end=Point(180, 100)))

        assert HandleDrag(session).handle_at(Pointer(GRIP)) is None
        assert CounterTool(session, Mock()).handles is None

    def test_cursors_point_the_way_handles_move(self, session: EditorSession) -> None:
        """Cursors follow the angle; the grip has its own."""
        box = HighlightShape(rect=BOX).with_angle(45)
        selected(session, box)
        tool = SelectTool(session, Mock())

        grip = GripPlace(GripSide.TOP).points(box, 1)[1]
        assert tool.cursor(Pointer(grip)) is CursorKind.ROTATE
        handles = box.handles()
        right = Pointer(handles[HandleRole.RIGHT])
        corner = Pointer(handles[HandleRole.BOTTOM_LEFT])
        assert tool.cursor(right) is CursorKind.RESIZE_FDIAG
        assert tool.cursor(corner) is CursorKind.RESIZE_H

    @pytest.mark.parametrize(
        ("view", "side", "inside"),
        [
            (Rect(0, 0, 300, 300), GripSide.TOP, False),
            (Rect(0, 90, 300, 300), GripSide.BOTTOM, False),
            (Rect(0, 90, 300, 60), GripSide.RIGHT, False),
            (Rect(0, 90, 185, 60), GripSide.LEFT, False),
            (Rect(95, 95, 90, 50), GripSide.TOP, True),
            (Rect(900, 900, 10, 10), GripSide.TOP, False),
            (None, GripSide.TOP, False),
        ],
        ids=["room", "no-top", "sides", "left", "inside", "off-screen", "unknown"],
    )
    def test_stands_where_it_can_be_seen(
        self, view: Rect | None, side: GripSide, *, inside: bool
    ) -> None:
        """The grip moves to the first side with room, else inside."""
        place = GripPlace.choose(HighlightShape(rect=BOX), 1, view)

        assert (place.side, place.inside) == (side, inside)

    @pytest.mark.parametrize(
        ("view", "angle"),
        [
            (Rect(-50, -50, 100, 100), 0),
            (Rect(-50, -50, 100, 100), 30),
            (Rect(300, 200, 400, 400), 0),
        ],
        ids=["zoomed-in", "zoomed-in-turned", "one-corner"],
    )
    def test_reachable_when_every_edge_is_out_of_view(
        self, session: EditorSession, view: Rect, angle: float
    ) -> None:
        """Zoomed into a big mark, the grip is in view, on it, and turns it."""
        big = HighlightShape(rect=Rect(-500, -400, 1000, 800)).with_angle(angle)
        mark = selected(session, big)
        place = GripPlace.choose(big, 0.5, view)
        stem, grip = place.points(big, 0.5)
        drag = HandleDrag(session)

        assert view.contains(grip)
        assert big.hit_test(grip, 0)
        assert stem == grip
        assert drag.begin(Pointer(grip, scale=0.5, view=view))
        drag.update(Pointer(grip.turned_about(Point(0, 0), 20), scale=0.5, view=view))
        assert angle_of(session, mark) == pytest.approx(angle + 20)
