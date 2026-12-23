"""The touch selection's geometry."""

from __future__ import annotations

import sys

import pytest
from PySide6.QtCore import QRect

from verdiclip.capture.gestures import ClickAction, ClickGestures, ClickOutput
from verdiclip.capture.stop_button import corner_opposite
from verdiclip.capture.touch import (
    HANDLES,
    Handle,
    Picked,
    TouchSelection,
    handle_at,
    touch_actions,
)
from verdiclip.geometry import Point, Rect
from verdiclip.platform.capture_exclusion import exclude_from_capture

DESKTOP = Rect(-100, 0, 1000, 800)
AREA = Rect(100, 100, 200, 100)


def selection(area: Rect = AREA, scale: float = 1.0) -> TouchSelection:
    """A selection with ``area`` drawn."""
    touch = TouchSelection()
    touch.press(area.top_left, scale, DESKTOP)
    touch.move(area.bottom_right)
    assert not touch.release(area.bottom_right)
    assert touch.picked is not None
    assert touch.picked.area == area
    return touch


def drag(touch: TouchSelection, start: Point, end: Point) -> Rect | None:
    """Drag once and return the area."""
    touch.press(start, 1.0, DESKTOP)
    touch.move(end)
    touch.release(end)
    return touch.picked.area if touch.picked is not None else None


@pytest.mark.parametrize("handle", HANDLES)
def test_each_handle_moves_only_its_edges(handle: Handle) -> None:
    """Each handle moves only its edges."""
    at = handle.on(AREA)
    result = drag(selection(), at, at + Point(10, 20))
    assert result is not None
    assert result.left == AREA.left + (10 if handle.h < 0 else 0)
    assert result.right == AREA.right + (10 if handle.h > 0 else 0)
    assert result.top == AREA.top + (20 if handle.v < 0 else 0)
    assert result.bottom == AREA.bottom + (20 if handle.v > 0 else 0)


def test_handle_reach_and_middle() -> None:
    """The nearest handle wins; the middle of a small area moves it."""
    assert handle_at(AREA, Point(85, 90), 20) == Handle(-1, -1)
    assert handle_at(AREA, Point(79, 100), 20) is None
    small = Rect(0, 0, 24, 24)
    assert handle_at(small, Point(12, 12), 20) is None
    assert handle_at(small, Point(22, 21), 20) == Handle(1, 1)


def test_dragging_a_corner_across_flips_and_never_vanishes() -> None:
    """Dragging a corner across flips it; an empty area is never kept."""
    touch = selection()
    assert drag(touch, Point(100, 100), Point(350, 250)) == Rect(300, 200, 50, 50)
    touch = selection()
    assert drag(touch, Point(100, 100), Point(300, 100)) == AREA


def test_area_stays_on_the_desktop() -> None:
    """Moving stops at the desktop's edge and resizing is cut there."""
    assert drag(selection(), Point(200, 150), Point(-900, -900)) == Rect(
        -100, 0, 200, 100
    )
    assert drag(selection(), Point(300, 200), Point(2000, 2000)) == Rect(
        100, 100, 800, 700
    )


def test_focus_is_the_edge_not_the_finger() -> None:
    """The magnifier follows the edge being placed, along its own axis."""
    touch = selection()
    touch.press(Point(309, 155), 1.0, DESKTOP)  # 9 px right of the right edge
    touch.move(Point(319, 190))
    assert touch.focus == Point(310, 150)
    touch.release(Point(319, 190))
    assert touch.focus is None
    touch.press(Point(200, 150), 1.0, DESKTOP)
    touch.move(Point(250, 150))
    assert touch.finger == Point(250, 150)
    assert touch.focus is None  # Moving the whole area places no single point


def test_slop_follows_the_monitor_scale() -> None:
    """A finger rolls as far on a dense display, in more pixels."""
    touch = TouchSelection()
    touch.press(Point(0, 0), 2.0, DESKTOP)
    touch.move(Point(20, 0))
    assert touch.is_tap(Point(20, 0))
    assert touch.release(Point(20, 0))
    touch.press(Point(0, 0), 2.0, DESKTOP)
    assert not touch.release(Point(20, 20))


def test_lost_contact_restores_the_selection() -> None:
    """Windows can take a contact away; the selection before it returns."""
    touch = selection()
    touch.press(Point(500, 500), 1.0, DESKTOP)
    touch.move(Point(700, 700))
    touch.abandon()
    assert touch.picked is not None
    assert touch.picked.area == AREA
    assert not touch.down
    touch.move(Point(1, 1))
    assert not touch.release(Point(1, 1))
    assert touch.picked.area == AREA


def test_pick_replaces_an_area() -> None:
    """A tap selects what is under it instead."""
    touch = selection()
    touch.pick(Point(1, 2))
    assert touch.picked == Picked(Point(1, 2))


def test_actions_leave_out_repeats_and_plain_ones() -> None:
    """Only distinct actions that differ from Capture are listed."""
    editor = ClickAction(output=ClickOutput.EDITOR)
    gestures = ClickGestures(*([ClickAction()] * 2), *([editor] * 4), ClickAction())
    assert touch_actions(gestures, drawn=False) == (("Editor only", editor),)
    assert touch_actions(ClickGestures(*([ClickAction()] * 7)), drawn=True) == ()


@pytest.mark.parametrize(
    ("at", "corner"),
    [
        (Point(10, 10), QRect(776, 680, 200, 48)),
        (Point(900, 700), QRect(24, 72, 200, 48)),
    ],
)
def test_stop_button_takes_the_far_corner(at: Point, corner: QRect) -> None:
    """The stop button takes the far corner."""
    assert corner_opposite(at, QRect(0, 0, 1000, 800), 200, 48) == corner


@pytest.mark.skipif(sys.platform == "win32", reason="Other systems only")
def test_other_systems_cannot_exclude_a_window() -> None:
    """Other systems cannot exclude a window."""
    assert not exclude_from_capture(1)


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 call")
def test_windows_refuses_a_window_that_does_not_exist() -> None:
    """Windows refuses a window that does not exist."""
    assert not exclude_from_capture(0)
