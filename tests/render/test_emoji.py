"""Emoji pictures: in color, trimmed, in proportion, and cached."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from verdiclip.render.emoji import EmojiArt


@pytest.fixture
def art(qapp: QApplication) -> EmojiArt:
    """Pictures in this system's emoji font."""
    del qapp
    if not EmojiArt.can_draw("👍"):
        pytest.skip("No color emoji font on this system")
    return EmojiArt()


def painted(art: EmojiArt, area: QRectF, *, scale: float = 1) -> QImage:
    """Return a 100 px clear image with an emoji painted in ``area``."""
    image = QImage(100, 100, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.scale(scale, scale)
    art.paint(painter, area, "👍")
    painter.end()
    return image


def shown(image: QImage) -> tuple[int, int, int, int]:
    """Return the left, top, right, and bottom of what is opaque."""
    points = [
        (x, y)
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).alpha() > 40
    ]
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return min(xs), min(ys), max(xs), max(ys)


def test_draws_in_color(art: EmojiArt) -> None:
    """A thumb is yellow, not the outline of one."""
    middle = painted(art, QRectF(0, 0, 100, 100)).pixelColor(50, 60)

    assert middle.red() > middle.blue() + 60


def test_fills_its_square(art: EmojiArt) -> None:
    """The picture reaches the handles around it."""
    left, top, right, bottom = shown(painted(art, QRectF(20, 20, 60, 60)))

    assert min(left, top) >= 19
    assert max(right, bottom) <= 80
    assert max(right - left, bottom - top) >= 56


def test_is_never_stretched(art: EmojiArt) -> None:
    """A wide area shows the same picture, centered."""
    wide = painted(art, QRectF(0, 30, 100, 40))

    assert wide == painted(art, QRectF(30, 30, 40, 40))


def test_empty_area_draws_nothing(art: EmojiArt) -> None:
    """Nothing fits in no room."""
    assert painted(art, QRectF(10, 10, 0, 0)).pixelColor(10, 10).alpha() == 0


def test_pictures_grow_in_doublings_and_are_reused(art: EmojiArt) -> None:
    """Dragging a handle doesn't draw the font at every size."""
    picture = art.picture("👍", 70)

    assert art.picture("👍", 120).cacheKey() == picture.cacheKey()
    assert art.picture("👍", 300).width() > picture.width()
    assert art.picture("👍", 99_999).width() <= 2048


def test_forgets_the_least_used_picture(art: EmojiArt) -> None:
    """The cache stays small."""
    del art
    small = EmojiArt(kept=2)
    first = small.picture("👍", 32).cacheKey()
    small.picture("🔥", 32)
    assert small.picture("👍", 32).cacheKey() == first
    small.picture("😀", 32)

    assert small.picture("👍", 32).cacheKey() == first
    fire = small.picture("🔥", 32).cacheKey()
    assert small.picture("🔥", 32).cacheKey() == fire


def test_knows_what_it_cannot_draw(art: EmojiArt) -> None:
    """Two emojis, or none, are not one picture."""
    assert not art.can_draw("👍🔥")
    assert not art.can_draw("")


def test_blank_text_gives_a_clear_picture(art: EmojiArt) -> None:
    """Something without ink doesn't fail."""
    assert art.picture(" ", 32).pixelColor(0, 0).alpha() == 0
