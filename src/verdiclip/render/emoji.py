"""Draw emojis as pictures in the system's color emoji font."""

from __future__ import annotations

import math
from collections import OrderedDict
from typing import Final

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QFont, QImage, QPainter, QTextLayout

# Windows has the first; the others let the app be developed elsewhere
EMOJI_FONTS: Final = ("Segoe UI Emoji", "Noto Color Emoji", "Apple Color Emoji")
_PICTURES_KEPT: Final = 64
_SMALLEST: Final = 32
_LARGEST: Final = 1024
# Room around the letter box for glyphs that reach past it
_ROOM: Final = 2
_CHECK_SIZE: Final = 32
# An emoji the font can't join into one glyph is drawn as several, side by side
_WIDEST: Final = 1.7


class EmojiArt:
    """Pictures of emojis, trimmed to what they show and cached by size."""

    def __init__(self, kept: int = _PICTURES_KEPT) -> None:
        self._kept = kept
        self._pictures: OrderedDict[tuple[str, int], QImage] = OrderedDict()

    @staticmethod
    def font(size: int) -> QFont:
        """Return the color emoji font at ``size`` pixels."""
        font = QFont()
        font.setFamilies(list(EMOJI_FONTS))
        font.setPixelSize(size)
        return font

    @staticmethod
    def can_draw(emoji: str) -> bool:
        """Return True if this system's font has ``emoji`` as one picture."""
        layout = QTextLayout(emoji, EmojiArt.font(_CHECK_SIZE))
        layout.beginLayout()
        line = layout.createLine()
        layout.endLayout()
        runs = layout.glyphRuns()
        return (
            bool(runs)
            and 0 < line.naturalTextWidth() <= _CHECK_SIZE * _WIDEST
            and all(0 not in run.glyphIndexes() for run in runs)
        )

    def paint(self, painter: QPainter, area: QRectF, emoji: str) -> None:
        """Draw ``emoji`` centered in ``area``, as large as fits, in proportion."""
        side = min(area.width(), area.height())
        if side <= 0:
            return
        scale = math.sqrt(abs(painter.deviceTransform().determinant()))
        picture = self.picture(emoji, side * scale)
        target = QRectF(0, 0, side, side)
        target.moveCenter(area.center())
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(target, picture, QRectF(picture.rect()))
        painter.restore()

    def picture(self, emoji: str, pixels: float) -> QImage:
        """Return a square picture of ``emoji`` at least about ``pixels`` wide.

        Sizes go up in doublings, so dragging a handle reuses a few pictures.
        """
        size = _SMALLEST
        while size < min(pixels, _LARGEST):
            size *= 2
        key = (emoji, size)
        cached = self._pictures.get(key)
        if cached is not None:
            self._pictures.move_to_end(key)
            return cached
        picture = self._draw(emoji, size)
        self._pictures[key] = picture
        if len(self._pictures) > self._kept:
            self._pictures.popitem(last=False)
        return picture

    @staticmethod
    def _draw(emoji: str, size: int) -> QImage:
        """Draw ``emoji`` in a letter box of ``size`` and trim it to a square."""
        side = size * _ROOM
        image = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setFont(EmojiArt.font(size))
        painter.drawText(image.rect(), int(Qt.AlignmentFlag.AlignCenter), emoji)
        painter.end()
        shown = EmojiArt._shown(image)
        edge = max(shown.width(), shown.height(), 1)
        square = QRect(0, 0, edge, edge)
        square.moveCenter(shown.center())
        return image.copy(square)  # Transparent where it reaches past the image

    @staticmethod
    def _shown(image: QImage) -> QRect:
        """Return the bounds of the pixels of ``image`` that aren't clear."""
        alpha = image.convertToFormat(QImage.Format.Format_Alpha8)
        data, stride = bytes(alpha.constBits()), alpha.bytesPerLine()
        left, right, rows = alpha.width(), 0, []
        for y in range(alpha.height()):
            row = data[y * stride : y * stride + alpha.width()]
            if not any(row):
                continue
            rows.append(y)
            left = min(left, len(row) - len(row.lstrip(b"\0")))
            right = max(right, len(row.rstrip(b"\0")))
        if not rows:
            return QRect()
        return QRect(left, rows[0], right - left, rows[-1] - rows[0] + 1)
