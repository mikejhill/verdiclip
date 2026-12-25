"""Text and position of the label beside a highlighted window or region."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics

from verdiclip.geometry import Point, Rect

LABEL_GAP: Final = 4
MAX_TITLE_WIDTH: Final = 480
_SEPARATOR: Final = " · "


def label_text(title: str, hint: str, metrics: QFontMetrics, room: float) -> str:
    """Return ``title`` and ``hint`` as one line at most ``room`` wide.

    Only the title is shortened, so the hint is readable beside any title.
    """
    suffix = _SEPARATOR + hint if hint else ""
    width = min(MAX_TITLE_WIDTH, int(room) - metrics.horizontalAdvance(suffix))
    shown = metrics.elidedText(title, Qt.TextElideMode.ElideRight, max(width, 0))
    return shown + suffix if shown else hint


def place_label(box: Point, area: Rect, room: Rect, avoid: Sequence[Rect]) -> Point:
    """Return the top left for a label of size ``box`` naming ``area``.

    It sits above the area, else below it. An area that leaves no space there,
    such as a maximized window, has it inside its bottom edge, else inside its
    top edge. Every spot is inside ``room``; the first one clear of ``avoid``
    wins, or the first one if none is.
    """
    x = max(room.left, min(area.left, room.right - box.x))
    lowest = room.bottom - box.y
    outside = [area.top - LABEL_GAP - box.y, area.bottom + LABEL_GAP]
    inside = [
        min(area.bottom, room.bottom) - LABEL_GAP - box.y,
        max(area.top, room.top) + LABEL_GAP,
    ]
    spots = [Point(x, y) for y in outside if room.top <= y <= lowest]
    spots += [Point(x, max(room.top, min(y, lowest))) for y in inside]
    clear = (
        spot
        for spot in spots
        if not any(Rect(spot.x, spot.y, box.x, box.y).intersects(r) for r in avoid)
    )
    return next(clear, spots[0])
