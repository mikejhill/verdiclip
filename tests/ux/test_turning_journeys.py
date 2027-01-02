"""Turning and proportional resizing with the mouse, in a real editor window."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from tests.ux.conftest import Pixels, User

from verdiclip.document.annotations import (
    Annotation,
    EllipseShape,
    HandleRole,
    HighlightShape,
    RectangleShape,
    TextNote,
    Turnable,
)
from verdiclip.document.commands import AddAnnotations
from verdiclip.document.style import RED, Style
from verdiclip.editor.rotation_grip import GRIP_GAP_PX
from verdiclip.geometry import Rect

pytestmark = pytest.mark.ux

SHIFT = Qt.KeyboardModifier.ShiftModifier


def only(user: User) -> Turnable:
    """Return the document's single annotation."""
    (mark,) = user.window.session.document.annotations
    assert isinstance(mark, Turnable)
    return mark


def place(user: User, mark: Annotation) -> None:
    """Add ``mark`` and select it with the Select tool."""
    session = user.window.session
    session.history.execute(AddAnnotations([mark], "Add"))
    user.key(Qt.Key.Key_V)
    session.selection.set([mark.id])


def shift_move(user: User, to: tuple[float, float]) -> None:
    """Move the held mouse to image pixel ``to`` with Shift down."""
    viewport = user.window.canvas.viewport()
    at = QPointF(user.view_point(*to))
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        at,
        QPointF(viewport.mapToGlobal(at.toPoint())),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        SHIFT,
    )
    QApplication.sendEvent(viewport, event)


class TestTurn:
    """UX-SEL-14 and UX-SEL-15."""

    def test_drag_the_grip_then_undo(self, user: User) -> None:
        """The grip above a new shape turns it; Ctrl+Z turns it back."""
        user.key(Qt.Key.Key_H)
        user.drag((100, 120), (200, 160))

        user.drag((150, 120 - GRIP_GAP_PX), (250, 140))
        user.snap("turned")

        assert only(user).angle == pytest.approx(90, abs=1)
        pixel = user.screen_pixels().pixelColor(user.view_point(150, 100))
        assert pixel.blue() < 200  # Highlighted where the turned bar reaches
        user.shortcut("Ctrl+Z")
        assert only(user).angle == 0

    def test_grip_stays_in_view_at_the_image_top(self, user: User) -> None:
        """With no room above, the grip below the shape turns it."""
        canvas = user.window.canvas
        canvas.set_zoom(4)
        canvas.verticalScrollBar().setValue(0)
        canvas.horizontalScrollBar().setValue(0)
        place(user, HighlightShape(rect=Rect(20, 1, 40, 20)))

        below = 21 + GRIP_GAP_PX / 4
        user.drag((40, below), (70, 11))

        assert only(user).angle == pytest.approx(-90, abs=2)

    def test_turned_label_is_typed_level(self, user: User) -> None:
        """Typing shows the box level; finishing turns it back with its label."""
        box = RectangleShape(rect=Rect(100, 100, 120, 40), style=Style(fill=RED))
        place(user, box.with_angle(90))

        user.double_click((160, 90))
        typing = user.screen_pixels()
        user.type_text("Hello")
        user.key(Qt.Key.Key_Escape)

        level, turned = user.view_point(105, 105), user.view_point(160, 65)
        assert Pixels.is_reddish(typing.pixelColor(level))
        assert Pixels.is_reddish(user.screen_pixels().pixelColor(turned))
        mark = only(user)
        assert isinstance(mark, RectangleShape)
        assert (mark.text, mark.angle) == ("Hello", 90)

    def test_turned_text_grows_from_its_corner(self, user: User) -> None:
        """Typing more into turned text keeps its first letter in place."""
        note = TextNote(rect=Rect(150, 100, 60, 24), text="ab").with_angle(40)
        place(user, note)
        before = only(user)

        center = before.frame.center
        user.double_click((center.x, center.y))
        user.type_text(" and much more")
        user.key(Qt.Key.Key_Escape)

        after = only(user)
        assert after.frame.width > before.frame.width
        corner = after.handles()[HandleRole.TOP_LEFT]
        assert corner.distance_to(before.handles()[HandleRole.TOP_LEFT]) < 0.01


class TestProportions:
    """UX-SEL-13."""

    @pytest.mark.parametrize(
        ("grab", "to", "expected"),
        [
            ((200, 150), (300, 160), Rect(100, 100, 200, 100)),
            ((200, 125), (300, 125), Rect(100, 75, 200, 100)),
        ],
        ids=["corner", "edge"],
    )
    def test_shift_keeps_the_proportions(
        self,
        user: User,
        grab: tuple[float, float],
        to: tuple[float, float],
        expected: Rect,
    ) -> None:
        """Shift while dragging a handle scales both sides together."""
        place(user, EllipseShape(rect=Rect(100, 100, 100, 50)))
        viewport = user.window.canvas.viewport()

        QTest.mousePress(
            viewport,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            user.view_point(*grab),
        )
        shift_move(user, to)
        QTest.mouseRelease(
            viewport, Qt.MouseButton.LeftButton, SHIFT, user.view_point(*to)
        )

        frame = only(user).frame
        for corner, wanted in zip(frame.corners, expected.corners, strict=True):
            assert corner.distance_to(wanted) < 1.5
        assert frame.width / frame.height == pytest.approx(2)
