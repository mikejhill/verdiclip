"""The overlay label: which text is shortened and where it goes."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st
from PySide6.QtGui import QFont, QFontMetrics
from pytestqt.qtbot import QtBot

from verdiclip.capture.label import MAX_TITLE_WIDTH, label_text, place_label
from verdiclip.geometry import Point, Rect

HINT = "Scroll: from here down · Clipboard and file"
LONG = "A window title that goes on and on " * 10
ROOM = Rect(0, 0, 2560, 1440)
BOX = Point(300, 24)


@pytest.fixture
def metrics(qtbot: QtBot) -> QFontMetrics:
    """Metrics of a font the size of the overlay's."""
    del qtbot
    font = QFont()
    font.setPixelSize(13)
    return QFontMetrics(font)


def test_short_title_is_shown_whole(metrics: QFontMetrics) -> None:
    """Nothing is cut when it fits."""
    assert label_text("Editor", HINT, metrics, 2000) == f"Editor · {HINT}"
    assert label_text("Editor", "", metrics, 2000) == "Editor"


def test_only_a_long_title_is_shortened(metrics: QFontMetrics) -> None:
    """The hint stays whole, and holding a key does not change the title."""
    plain = label_text(LONG, "", metrics, 2000)
    assert plain.endswith("…")
    assert metrics.horizontalAdvance(plain) <= MAX_TITLE_WIDTH
    assert label_text(LONG, HINT, metrics, 2000) == f"{plain} · {HINT}"


def test_a_narrow_monitor_shortens_the_title_further(metrics: QFontMetrics) -> None:
    """The label fits the monitor; the title goes before the hint does."""
    room = metrics.horizontalAdvance(HINT) + 80
    text = label_text(LONG, HINT, metrics, room)
    assert text.startswith("A")
    assert text.endswith(f"… · {HINT}")
    assert metrics.horizontalAdvance(text) <= room
    assert label_text(LONG, HINT, metrics, 10) == HINT


def test_hint_without_a_title(metrics: QFontMetrics) -> None:
    """An untitled window shows the hint without a stray separator."""
    assert label_text("", HINT, metrics, 2000) == HINT


@pytest.mark.parametrize(
    ("area", "expected"),
    [
        (Rect(100, 200, 800, 600), Point(100, 172)),  # Above
        (Rect(100, 28, 800, 600), Point(100, 0)),  # Just fits above
        (Rect(0, 0, 2560, 1392), Point(0, 1396)),  # Below, over the taskbar
        (Rect(0, 0, 2560, 1412), Point(0, 1416)),  # Just fits below
        (Rect(0, 0, 2560, 1413), Point(0, 1385)),  # Inside
        (Rect(0, 0, 2560, 1440), Point(0, 1412)),  # Maximized, no taskbar
        (Rect(-8, -8, 2576, 1456), Point(0, 1412)),  # Reaching off the monitor
        (Rect(2500, 200, 60, 60), Point(2260, 172)),  # Kept off the right edge
    ],
)
def test_first_spot_with_room_is_used(area: Rect, expected: Point) -> None:
    """Above, else below, else inside the bottom edge."""
    assert place_label(BOX, area, ROOM, []) == expected


def test_label_moves_away_from_what_would_cover_it() -> None:
    """With the pointer at the bottom, the label is inside the top edge."""
    assert place_label(BOX, ROOM, ROOM, [Rect(10, 1420, 0, 0)]) == Point(0, 4)
    everything = [ROOM]
    assert place_label(BOX, ROOM, ROOM, everything) == Point(0, 1412)


@given(
    x=st.integers(-3000, 3000),
    y=st.integers(-2000, 2000),
    width=st.integers(1, 6000),
    height=st.integers(1, 4000),
)
def test_label_is_always_on_the_monitor(
    x: int, y: int, width: int, height: int
) -> None:
    """Wherever the window is, its label can be read."""
    spot = place_label(BOX, Rect(x, y, width, height), ROOM, [])
    assert 0 <= spot.x <= ROOM.right - BOX.x
    assert 0 <= spot.y <= ROOM.bottom - BOX.y
