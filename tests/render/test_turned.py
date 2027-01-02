"""Test that turned annotations are painted turned, in exports and on screen."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter

from verdiclip.document.annotations import (
    Annotation,
    HighlightShape,
    ObfuscateShape,
    RectangleShape,
    TextNote,
)
from verdiclip.document.commands import AddAnnotations
from verdiclip.document.document import Document
from verdiclip.document.style import BLACK, RED, Style
from verdiclip.geometry import Point, Rect
from verdiclip.render.renderer import Renderer

pytestmark = pytest.mark.usefixtures("qapp")

BAR = Rect(50, 90, 100, 20)  # Level on a 200x200 image, about its center


def painted(image: QImage, mark: Annotation) -> QImage:
    """Return ``image`` exported with ``mark`` on it."""
    document = Document(image)
    AddAnnotations([mark], "Add").apply(document)
    return Renderer().flatten(document)


def white() -> QImage:
    """Return a white 200x200 image."""
    image = QImage(200, 200, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    return image


def test_bar_is_painted_where_it_is_hit() -> None:
    """A bar turned a quarter covers the upright strip, not the level one."""
    bar = HighlightShape(rect=BAR, style=Style(fill=RED)).with_angle(90)

    result = painted(white(), bar)

    assert result.pixelColor(100, 55).green() < 100
    assert result.pixelColor(55, 100) == QColor("white")


@pytest.mark.parametrize("angle", [30, 90, -135])
def test_obfuscation_hides_everything_inside(angle: float) -> None:
    """No original pixel survives inside a turned region, and none outside changes."""
    image = white()
    painter = QPainter(image)
    for x in range(0, 200, 2):  # One-pixel stripes: lost once averaged
        painter.fillRect(x, 0, 1, 200, Qt.GlobalColor.black)
    painter.end()
    shape = ObfuscateShape(rect=BAR, style=Style(width=10)).with_angle(angle)

    result = painted(image, shape)

    inner, outer = shape.rect.adjusted(-1.5), shape.rect.adjusted(1.5)
    for x in range(200):
        for y in range(200):
            level = shape.to_upright(Point(x + 0.5, y + 0.5))
            value = result.pixelColor(x, y).red()
            if inner.contains(level):
                assert 60 < value < 200
            elif not outer.contains(level):
                assert value in (0, 255)


@pytest.mark.parametrize("angle", [0, 90, 180, -90])
def test_shadow_always_falls_down_and_right(angle: float) -> None:
    """Turning a box does not turn the light."""
    square = Rect(70, 70, 60, 60)
    style = Style(stroke=BLACK, fill=RED, width=2, shadow=True)
    for mark in (
        RectangleShape(rect=square, style=style),
        TextNote(rect=square, text="", style=style, auto_fit=False),
    ):
        result = painted(white(), mark.with_angle(angle))

        assert result.pixelColor(134, 110).red() < 250
        assert result.pixelColor(110, 134).red() < 250
        assert result.pixelColor(64, 90) == QColor("white")
        assert result.pixelColor(90, 64) == QColor("white")


def test_letters_cast_their_shadow_down_and_right() -> None:
    """A bare caption's shadow is offset the same way at any angle."""
    style = Style(stroke=RED, font_size=40, shadow=True)
    note = TextNote(rect=Rect(70, 70, 60, 60), text="I", style=style)
    top = painted(white(), note.with_angle(180))

    def dark(color: QColor) -> bool:
        return color.red() < 200

    def reddish(color: QColor) -> bool:
        return color.red() > 200 and color.green() < 120

    spots = [(x, y) for x in range(200) for y in range(200)]
    shade = [p for p in spots if dark(top.pixelColor(*p))]
    ink = [p for p in spots if reddish(top.pixelColor(*p))]
    assert shade
    assert ink
    assert max(x for x, _ in shade) > max(x for x, _ in ink)
    assert max(y for _, y in shade) > max(y for _, y in ink)
