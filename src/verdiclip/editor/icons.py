"""Vector-drawn toolbar icons, tinted to the current palette."""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPixmapCache,
    QPolygonF,
)

from verdiclip.editor.session import ToolId

SIZE: Final = 48  # Drawn at 2x and scaled down for crisp high-DPI icons
DISABLED_OPACITY: Final = 0.35
GEAR_TEETH: Final = 6
GEAR_TIP_RADIUS: Final = 20.0
GEAR_ROOT_RADIUS: Final = 14.5
GEAR_TIP_HALF_ANGLE: Final = 11.0  # Degrees either side of a tooth's center
GEAR_ROOT_HALF_ANGLE: Final = 19.0


def cached_pixmap(
    name: str, size: int, draw: Callable[[QPainter], None], pen: QPen | None = None
) -> QPixmap:
    """Return a square pixmap painted by ``draw``, kept in Qt's pixmap cache.

    Every editor window needs dozens of small pictures before it can show.
    """
    key = f"verdiclip-{name}"
    pixmap = QPixmap()
    if QPixmapCache.find(key, pixmap):
        return pixmap
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if pen is not None:
            painter.setPen(pen)
        draw(painter)
    finally:
        painter.end()
    QPixmapCache.insert(key, pixmap)
    return pixmap


class IconFactory:
    """Draw simple, consistent icons for tools and actions."""

    def __init__(self, ink: QColor, chosen: QColor | None = None) -> None:
        self._ink = ink
        self._chosen = chosen  # Ink of the active tool, if it differs
        # Contrasting color for glyph details drawn on top of ink
        light_ink = ink.lightness() > 128  # noqa: PLR2004 — midpoint of 0-255
        self._paper = QColor(30, 30, 30) if light_ink else QColor(255, 255, 255)

    def tool(self, tool: ToolId) -> QIcon:
        """Return the icon for ``tool``."""
        icon = self._icon(self._tool_pixmap(tool))
        if self._chosen is not None:
            chosen = IconFactory(self._chosen)._tool_pixmap(tool)
            icon.addPixmap(chosen, QIcon.Mode.Normal, QIcon.State.On)
        return icon

    def _tool_pixmap(self, tool: ToolId) -> QPixmap:
        """Return the glyph for ``tool`` in this factory's ink."""
        return self._drawn(f"tool-{tool}", lambda p: self._draw_tool(p, tool))

    def action(self, name: str) -> QIcon:
        """Return the icon for a command action (copy_image, zoom_in, ...)."""
        pixmap = self._drawn(f"action-{name}", lambda p: self._draw_action(p, name))
        return self._icon(pixmap)

    def brand(self, size: int = 64) -> QIcon:
        """Return the capture-corner V, keeping its SVG for every display scale."""
        source = Path(__file__).parents[1] / "assets" / "brand.svg"
        icon = QIcon(str(source))
        # Prime the requested raster size; Qt retains the vector for other sizes.
        icon.addPixmap(icon.pixmap(size, size))
        return icon

    def style(self, name: str) -> QIcon:
        """Return the icon for a style-bar toggle (align_left, shadow, ...)."""
        pixmap = self._drawn(f"style-{name}", lambda p: self._draw_style(p, name))
        return self._icon(pixmap)

    def color(self, name: str, color: QColor | None) -> QIcon:
        """Return the glyph for what a color is for, over a bar of ``color``.

        With no color the bar is empty and struck through.
        """

        def draw(p: QPainter) -> None:
            p.save()
            p.translate(5, -1)
            p.scale(0.79, 0.79)  # Leaves room for the bar
            p.setPen(self._pen(4))
            self._draw_purpose(p, name)
            p.restore()
            bar = QRectF(5, 37, 38, 9)
            p.setPen(QPen(QColor(128, 136, 133), 2.2))
            if color is not None:
                # On white, as a see-through color is seen on most images
                p.setBrush(Qt.GlobalColor.white)
                p.drawRoundedRect(bar, 2.5, 2.5)
                p.setBrush(color)
            p.drawRoundedRect(bar, 2.5, 2.5)
            if color is None:
                p.setPen(QPen(QColor(220, 0, 0), 3))
                p.drawLine(QPointF(18, 46), QPointF(30, 37))

        shade = "none" if color is None else f"{color.rgba():08x}"
        return QIcon(self._drawn(f"color-{name}-{shade}", draw))

    # Internals

    def _draw_purpose(self, p: QPainter, name: str) -> None:
        """Draw what a color is for."""
        if name == "line":
            self._draw_pencil(p)
        elif name == "letter":
            self._draw_t(p, QRectF(8, 7, 32, 34))
        elif name == "marker":
            self._draw_marker(p)
        elif name == "outline":
            p.setPen(self._pen(6))
            p.drawRoundedRect(QRectF(8, 8, 32, 32), 5, 5)
        else:  # fill: a tipped bucket and the drop leaving it
            p.drawPolygon(
                QPolygonF(
                    [QPointF(20, 8), QPointF(36, 24), QPointF(20, 40), QPointF(4, 24)]
                )
            )
            p.setBrush(self._ink)
            p.drawPolygon(QPolygonF([QPointF(5, 24), QPointF(35, 24), QPointF(20, 39)]))
            p.drawLine(QPointF(20, 8), QPointF(14, 3))
            p.drawEllipse(QPointF(42, 36), 2.5, 4)

    def _drawn(self, glyph: str, draw: Callable[[QPainter], None]) -> QPixmap:
        """Return ``glyph`` in this ink; each window shares one drawing of it."""
        return cached_pixmap(f"{glyph}-{self._ink.rgba():08x}", SIZE, draw, self._pen())

    @staticmethod
    def _icon(pixmap: QPixmap) -> QIcon:
        """Return an icon that fades when disabled; Qt's own barely changes."""

        def fade(painter: QPainter) -> None:
            painter.setOpacity(DISABLED_OPACITY)
            painter.drawPixmap(0, 0, pixmap)

        icon = QIcon(pixmap)
        faded = cached_pixmap(f"faded-{pixmap.cacheKey()}", SIZE, fade)
        icon.addPixmap(faded, QIcon.Mode.Disabled)
        return icon

    def _draw_style(self, p: QPainter, name: str) -> None:
        """Draw the glyph for style toggle ``name``."""
        lengths = (32, 22, 32, 18)
        if name in {"align_left", "align_center", "align_right"}:
            share = {"align_left": 0.0, "align_center": 0.5, "align_right": 1.0}[name]
            for row, length in enumerate(lengths):
                x = 8 + (32 - length) * share
                y = 12 + 8 * row
                p.drawLine(QPointF(x, y), QPointF(x + length, y))
        elif name in {"align_top", "align_middle", "align_bottom"}:
            p.setPen(self._pen(3))
            p.drawRect(QRectF(6, 6, 36, 36))
            p.setPen(self._pen(4))
            top = {"align_top": 14.0, "align_middle": 20.5, "align_bottom": 27.0}[name]
            for row in range(2):
                p.drawLine(QPointF(14, top + 7 * row), QPointF(34, top + 7 * row))
        elif name == "shadow":
            shade = QColor(self._ink)
            shade.setAlpha(110)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(shade)
            p.drawRect(QRectF(14, 16, 28, 24))
            p.setPen(self._pen(3))
            p.setBrush(self._paper)
            p.drawRect(QRectF(7, 8, 28, 24))
        elif name == "width":
            for y, width in ((10.0, 2.5), (21.0, 5.0), (35.0, 9.0)):
                p.setPen(self._pen(width))
                p.drawLine(QPointF(10, y), QPointF(38, y))
        elif name == "pixels":
            self._draw_mosaic(p)
        else:  # auto_fit: a "T" hugged by corner brackets
            self._draw_t(p, QRectF(16, 15, 16, 19))
            p.setPen(self._pen(3))
            for x, y, dx, dy in (
                (7, 7, 1, 1),
                (41, 7, -1, 1),
                (7, 41, 1, -1),
                (41, 41, -1, -1),
            ):
                p.drawPolyline(
                    QPolygonF(
                        [QPointF(x, y + 9 * dy), QPointF(x, y), QPointF(x + 9 * dx, y)]
                    )
                )

    def _pen(self, width: float = 3.5) -> QPen:
        """Return an ink pen."""
        return QPen(
            self._ink,
            width,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )

    def _draw_t(self, p: QPainter, bounds: QRectF) -> None:
        """Draw a fixed toolbar symbol without resolving any text font."""
        x, y, width, height = (bounds.x(), bounds.y(), bounds.width(), bounds.height())
        # Keep the small auto-fit stem legible after rasterizing to a 16px icon.
        stem_width = max(width / 4, 5.0)
        stem_left = x + (width - stem_width) / 2
        stem_right = stem_left + stem_width
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._ink)
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(x, y),
                    QPointF(x + width, y),
                    QPointF(x + width, y + height / 4),
                    QPointF(stem_right, y + height / 4),
                    QPointF(stem_right, y + height),
                    QPointF(stem_left, y + height),
                    QPointF(stem_left, y + height / 4),
                    QPointF(x, y + height / 4),
                ]
            )
        )

    def _draw_tool(self, p: QPainter, tool: ToolId) -> None:  # noqa: C901, PLR0912 — one glyph per tool
        """Draw the glyph for ``tool``."""
        if tool is ToolId.SELECT:
            p.setBrush(self._ink)
            p.drawPolygon(
                QPolygonF(
                    [
                        QPointF(14, 8),
                        QPointF(14, 38),
                        QPointF(22, 30),
                        QPointF(28, 42),
                        QPointF(33, 40),
                        QPointF(27, 28),
                        QPointF(37, 28),
                    ]
                )
            )
        elif tool is ToolId.CROP:
            p.drawPolyline(
                QPolygonF([QPointF(14, 6), QPointF(14, 34), QPointF(42, 34)])
            )
            p.drawPolyline(
                QPolygonF([QPointF(6, 14), QPointF(34, 14), QPointF(34, 42)])
            )
        elif tool is ToolId.RECTANGLE:
            p.drawRoundedRect(QRectF(7, 10, 34, 28), 5, 5)
        elif tool is ToolId.ELLIPSE:
            p.drawEllipse(QRectF(7, 9, 34, 30))
        elif tool is ToolId.LINE:
            p.drawLine(QPointF(9, 39), QPointF(39, 9))
        elif tool is ToolId.ARROW:
            p.drawLine(QPointF(9, 39), QPointF(38, 10))
            p.drawPolyline(QPolygonF([QPointF(20, 9), QPointF(39, 9), QPointF(39, 28)]))
        elif tool is ToolId.TEXT:
            self._draw_t(p, QRectF(12, 11, 24, 27))
        elif tool is ToolId.COUNTER:
            p.setBrush(self._ink)
            p.drawEllipse(QRectF(8, 8, 32, 32))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._paper)
            p.drawPolygon(
                QPolygonF(
                    [
                        QPointF(17, 20),
                        QPointF(22, 16),
                        QPointF(27, 16),
                        QPointF(27, 30),
                        QPointF(31, 30),
                        QPointF(31, 34),
                        QPointF(18, 34),
                        QPointF(18, 30),
                        QPointF(23, 30),
                        QPointF(23, 21),
                        QPointF(20, 23),
                    ]
                )
            )
        elif tool is ToolId.HIGHLIGHT:
            self._draw_highlighter(p)
        elif tool is ToolId.BRUSH_HIGHLIGHT:
            self._draw_highlight_brush(p)
        elif tool is ToolId.OBFUSCATE:
            self._draw_mosaic(p)
        elif tool is ToolId.EMOJI:
            p.drawEllipse(QRectF(7, 7, 34, 34))
            p.drawArc(QRectF(15, 14, 18, 20), 200 * 16, 140 * 16)
            p.setBrush(self._ink)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QRectF(15.5, 17, 5, 5))
            p.drawEllipse(QRectF(27.5, 17, 5, 5))
        else:
            path = QPainterPath(QPointF(8, 34))
            path.cubicTo(QPointF(16, 6), QPointF(24, 44), QPointF(40, 12))
            p.drawPath(path)

    def _draw_highlighter(self, p: QPainter) -> None:
        """A marker over the stroke it leaves."""
        p.save()
        stroke = self._pen(6)
        stroke.setColor(QColor(250, 204, 21))
        p.setPen(stroke)
        p.drawLine(QPointF(9, 41), QPointF(39, 41))
        p.restore()
        self._draw_marker(p)

    def _draw_highlight_brush(self, p: QPainter) -> None:
        """A paintbrush over the wavy stroke it leaves."""
        p.save()
        stroke = self._pen(6)
        stroke.setColor(QColor(250, 204, 21))
        p.setPen(stroke)
        wave = QPainterPath(QPointF(7, 40))
        wave.cubicTo(QPointF(17, 32), QPointF(27, 48), QPointF(41, 38))
        p.drawPath(wave)
        p.restore()
        p.drawLine(QPointF(40, 6), QPointF(27, 19))
        tip = QPainterPath(QPointF(22, 16))
        tip.lineTo(30, 24)
        tip.cubicTo(QPointF(28, 32), QPointF(19, 32), QPointF(11, 30))
        tip.cubicTo(QPointF(16, 27), QPointF(14, 19), QPointF(22, 16))
        p.drawPath(tip)

    @staticmethod
    def _draw_marker(p: QPainter) -> None:
        """A marker pen, tip down."""
        p.drawPolygon(
            QPolygonF(
                [QPointF(32, 6), QPointF(41, 15), QPointF(25, 31), QPointF(16, 22)]
            )
        )
        p.drawPolyline(QPolygonF([QPointF(16, 22), QPointF(13, 33), QPointF(25, 31)]))

    def _draw_mosaic(self, p: QPainter) -> None:
        """Pixels: the image as the obfuscate tool leaves it."""
        p.drawRoundedRect(QRectF(7, 7, 34, 34), 5, 5)
        p.setPen(Qt.PenStyle.NoPen)
        faint = QColor(self._ink)
        faint.setAlpha(110)
        for row in range(3):
            for col in range(3):
                color = self._ink if (row + col) % 2 == 0 else faint
                p.fillRect(QRectF(12 + col * 8, 12 + row * 8, 8, 8), color)

    def _draw_action(self, p: QPainter, name: str) -> None:
        """Draw the glyph for action ``name``."""
        drawers = {
            "menu": self._draw_menu,
            "list": self._draw_chevron,
            "copy_image": self._draw_copy,
            "undo": lambda q: self._draw_undo(q, mirrored=False),
            "redo": lambda q: self._draw_undo(q, mirrored=True),
            "rotate_left": lambda q: self._draw_rotate(q, mirrored=True),
            "rotate_right": lambda q: self._draw_rotate(q, mirrored=False),
            "flip_horizontal": lambda q: self._draw_flip(q, upright=False),
            "flip_vertical": lambda q: self._draw_flip(q, upright=True),
            "resize": self._draw_resize,
            "settings": self._draw_gear,
            "more_right": lambda q: self._draw_chevrons(q, down=False),
            "more_down": lambda q: self._draw_chevrons(q, down=True),
            "zoom_in": lambda q: self._draw_plus(q, upright=True),
            "zoom_out": lambda q: self._draw_plus(q, upright=False),
            "region": self._draw_region,
            "window": self._draw_window,
            "fullscreen": self._draw_monitor,
            "repeat": self._draw_repeat,
            "scrolling": self._draw_scrolling,
            "delayed": self._draw_clock,
            "new_window": self._draw_new_window,
            "open": self._draw_picture,
            "folder": self._draw_folder,
            "update": self._draw_download,
            "about": self._draw_info,
            "exit": self._draw_exit,
            "general": self._draw_sliders,
            "hotkeys": self._draw_keyboard,
            "modifiers": self._draw_pointer_click,
            "editor": self._draw_pencil,
            "output": self._draw_folder,
            "recording": self._draw_record,
            "record": self._draw_record,
            "stop": self._draw_stop,
            "pause": self._draw_pause,
            "play": self._draw_play,
            "close": self._draw_cross,
            "speaker": lambda q: self._draw_speaker(q, on=True),
            "speaker_off": lambda q: self._draw_speaker(q, on=False),
            "cut": self._draw_scissors,
            "keep_only": self._draw_keep_only,
            "put_back": self._draw_put_back,
            "microphone": lambda q: self._draw_microphone(q, on=True),
            "microphone_off": lambda q: self._draw_microphone(q, on=False),
        }
        drawers[name](p)

    def _draw_record(self, p: QPainter) -> None:
        """A ring around a solid dot."""
        p.drawEllipse(QPointF(24, 24), 17, 17)
        p.setBrush(self._ink)
        p.drawEllipse(QPointF(24, 24), 7, 7)

    def _draw_stop(self, p: QPainter) -> None:
        """A solid square."""
        p.setBrush(self._ink)
        p.drawRoundedRect(QRectF(12, 12, 24, 24), 3, 3)

    def _draw_pause(self, p: QPainter) -> None:
        """Two solid bars."""
        p.setBrush(self._ink)
        for x in (12, 29):
            p.drawRoundedRect(QRectF(x, 10, 7, 28), 2, 2)

    def _draw_play(self, p: QPainter) -> None:
        """A solid triangle."""
        p.setBrush(self._ink)
        p.drawPolygon(QPolygonF([QPointF(14, 9), QPointF(39, 24), QPointF(14, 39)]))

    @staticmethod
    def _draw_cross(p: QPainter) -> None:
        """Two crossed lines."""
        p.drawLine(QPointF(12, 12), QPointF(36, 36))
        p.drawLine(QPointF(36, 12), QPointF(12, 36))

    def _draw_speaker(self, p: QPainter, *, on: bool) -> None:
        """A loudspeaker with sound waves, or a cross when off."""
        cone = [(6, 18), (14, 18), (24, 9), (24, 39), (14, 30), (6, 30)]
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in cone]))
        if on:
            p.drawArc(QRectF(20, 17, 14, 14), -60 * 16, 120 * 16)
            p.drawArc(QRectF(17, 10, 24, 28), -60 * 16, 120 * 16)
            return
        p.drawLine(QPointF(31, 19), QPointF(41, 29))
        p.drawLine(QPointF(41, 19), QPointF(31, 29))

    @staticmethod
    def _draw_scissors(p: QPainter) -> None:
        """Open scissors, pointing up."""
        p.drawEllipse(QPointF(14, 36), 6, 6)
        p.drawEllipse(QPointF(34, 36), 6, 6)
        p.drawLine(QPointF(17, 31), QPointF(32, 6))
        p.drawLine(QPointF(31, 31), QPointF(16, 6))

    def _draw_keep_only(self, p: QPainter) -> None:
        """A solid part between two brackets."""
        for edge, inner in ((6, 13), (42, 35)):
            p.drawPolyline(
                QPolygonF(
                    [
                        QPointF(x, y)
                        for x, y in ((inner, 9), (edge, 9), (edge, 39), (inner, 39))
                    ]
                )
            )
        p.setBrush(self._ink)
        p.drawRoundedRect(QRectF(17, 17, 14, 14), 2, 2)

    @staticmethod
    def _draw_put_back(p: QPainter) -> None:
        """An arrow down into a gap."""
        p.drawLine(QPointF(24, 6), QPointF(24, 30))
        p.drawPolyline(QPolygonF([QPointF(15, 21), QPointF(24, 30), QPointF(33, 21)]))
        p.drawPolyline(
            QPolygonF(
                [QPointF(x, y) for x, y in ((6, 28), (6, 41), (42, 41), (42, 28))]
            )
        )

    def _draw_microphone(self, p: QPainter, *, on: bool) -> None:
        """A microphone on its stand, struck through when off."""
        p.drawRoundedRect(QRectF(18, 5, 12, 24), 6, 6)
        p.drawArc(QRectF(11, 13, 26, 24), 180 * 16, 180 * 16)
        p.drawLine(QPointF(24, 37), QPointF(24, 43))
        if not on:
            p.drawLine(QPointF(8, 8), QPointF(40, 40))

    @staticmethod
    def _draw_chevrons(p: QPainter, *, down: bool) -> None:
        """Two chevrons toward the controls that did not fit."""
        for start in (12.0, 24.0):
            points = [(start, 12.0), (start + 12, 24.0), (start, 36.0)]
            p.drawPolyline(
                QPolygonF([QPointF(y, x) if down else QPointF(x, y) for x, y in points])
            )

    @staticmethod
    def _draw_chevron(p: QPainter) -> None:
        """One chevron pointing down, for a list that opens there."""
        p.drawPolyline(QPolygonF([QPointF(13, 19), QPointF(24, 30), QPointF(35, 19)]))

    @staticmethod
    def _draw_menu(p: QPainter) -> None:
        """Three lines: a menu."""
        for y in (12, 24, 36):
            p.drawLine(QPointF(7, y), QPointF(41, y))

    @staticmethod
    def _draw_plus(p: QPainter, *, upright: bool) -> None:
        """A plus, or a minus without the upright stroke."""
        p.drawLine(QPointF(12, 24), QPointF(36, 24))
        if upright:
            p.drawLine(QPointF(24, 12), QPointF(24, 36))

    @staticmethod
    def _mirror(p: QPainter) -> None:
        """Draw what follows with left and right swapped."""
        p.translate(SIZE, 0)
        p.scale(-1, 1)

    def _draw_undo(self, p: QPainter, *, mirrored: bool) -> None:
        """An arrow turning back to the left, or to the right for redo."""
        if mirrored:
            self._mirror(p)
        path = QPainterPath(QPointF(8, 18))
        path.lineTo(30, 18)
        path.arcTo(QRectF(20, 18, 20, 20), 90, -180)
        path.lineTo(18, 38)
        p.drawPath(path)
        p.drawPolyline(QPolygonF([QPointF(17, 9), QPointF(8, 18), QPointF(17, 27)]))

    def _draw_rotate(self, p: QPainter, *, mirrored: bool) -> None:
        """A picture with an arrow turning it clockwise, or the other way."""
        if mirrored:
            self._mirror(p)
        p.drawRoundedRect(QRectF(6, 20, 22, 22), 3, 3)
        path = QPainterPath(QPointF(20, 8))
        path.lineTo(26, 8)
        path.arcTo(QRectF(14, 8, 24, 24), 90, -90)
        path.lineTo(38, 26)
        p.drawPath(path)
        p.drawPolyline(QPolygonF([QPointF(31, 20), QPointF(38, 27), QPointF(45, 20)]))

    def _draw_flip(self, p: QPainter, *, upright: bool) -> None:
        """A shape and its solid mirror image, on either side of a line."""
        if upright:
            p.translate(SIZE, 0)
            p.rotate(90)
        p.drawLine(QPointF(24, 6), QPointF(24, 42))
        shape = [QPointF(17, 12), QPointF(17, 36), QPointF(5, 36)]
        p.drawPolygon(QPolygonF(shape))
        p.setBrush(self._ink)
        p.drawPolygon(QPolygonF([QPointF(SIZE - q.x(), q.y()) for q in shape]))

    @staticmethod
    def _draw_resize(p: QPainter) -> None:
        """A double arrow from corner to corner."""
        p.drawLine(QPointF(9, 39), QPointF(39, 9))
        p.drawPolyline(QPolygonF([QPointF(25, 8), QPointF(40, 8), QPointF(40, 23)]))
        p.drawPolyline(QPolygonF([QPointF(8, 25), QPointF(8, 40), QPointF(23, 40)]))

    @staticmethod
    def _draw_region(p: QPainter) -> None:
        """Four capture corners around a dot."""
        for x, y, dx, dy in (
            (8, 8, 1, 1),
            (40, 8, -1, 1),
            (8, 40, 1, -1),
            (40, 40, -1, -1),
        ):
            p.drawPolyline(
                QPolygonF(
                    [QPointF(x, y + 9 * dy), QPointF(x, y), QPointF(x + 9 * dx, y)]
                )
            )
        p.drawEllipse(QPointF(24, 24), 5, 5)

    @staticmethod
    def _draw_window(p: QPainter) -> None:
        """A window with a title bar."""
        p.drawRoundedRect(QRectF(7, 9, 34, 30), 5, 5)
        p.drawLine(QPointF(7, 18), QPointF(41, 18))

    @staticmethod
    def _draw_monitor(p: QPainter) -> None:
        """A monitor on its stand."""
        p.drawRoundedRect(QRectF(6, 8, 36, 25), 4, 4)
        p.drawLine(QPointF(24, 33), QPointF(24, 41))
        p.drawLine(QPointF(16, 41), QPointF(32, 41))

    @staticmethod
    def _draw_repeat(p: QPainter) -> None:
        """A circular arrow."""
        # Qt counts sixteenths of a degree, counterclockwise from three o'clock
        p.drawArc(QRectF(9, 9, 30, 30), 20 * 16, 290 * 16)
        p.drawPolyline(QPolygonF([QPointF(39, 8), QPointF(38, 19), QPointF(27, 18)]))

    @staticmethod
    def _draw_scrolling(p: QPainter) -> None:
        """A tall page with an arrow running down it."""
        p.drawRoundedRect(QRectF(11, 6, 26, 36), 5, 5)
        p.drawLine(QPointF(24, 14), QPointF(24, 33))
        p.drawPolyline(QPolygonF([QPointF(18, 27), QPointF(24, 33), QPointF(30, 27)]))

    @staticmethod
    def _draw_clock(p: QPainter) -> None:
        """A clock face."""
        p.drawEllipse(QRectF(7, 7, 34, 34))
        p.drawPolyline(QPolygonF([QPointF(24, 14), QPointF(24, 24), QPointF(31, 28)]))

    def _draw_new_window(self, p: QPainter) -> None:
        """A window holding a plus."""
        p.drawRoundedRect(QRectF(7, 7, 34, 34), 6, 6)
        p.drawLine(QPointF(24, 16), QPointF(24, 32))
        p.drawLine(QPointF(16, 24), QPointF(32, 24))

    @staticmethod
    def _draw_picture(p: QPainter) -> None:
        """A framed landscape."""
        p.drawRoundedRect(QRectF(7, 9, 34, 30), 5, 5)
        p.drawEllipse(QPointF(17, 18), 2.5, 2.5)
        p.drawPolyline(
            QPolygonF(
                [
                    QPointF(9, 35),
                    QPointF(20, 26),
                    QPointF(26, 31),
                    QPointF(32, 23),
                    QPointF(40, 31),
                ]
            )
        )

    @staticmethod
    def _draw_folder(p: QPainter) -> None:
        """A folder with its tab."""
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(7, 10),
                    QPointF(19, 10),
                    QPointF(23, 15),
                    QPointF(41, 15),
                    QPointF(41, 38),
                    QPointF(7, 38),
                ]
            )
        )

    @staticmethod
    def _draw_download(p: QPainter) -> None:
        """An arrow landing in a tray."""
        p.drawLine(QPointF(24, 7), QPointF(24, 29))
        p.drawPolyline(QPolygonF([QPointF(15, 21), QPointF(24, 30), QPointF(33, 21)]))
        p.drawPolyline(
            QPolygonF(
                [QPointF(8, 32), QPointF(8, 40), QPointF(40, 40), QPointF(40, 32)]
            )
        )

    @staticmethod
    def _draw_info(p: QPainter) -> None:
        """The letter i in a circle, drawn as strokes."""
        p.drawEllipse(QRectF(7, 7, 34, 34))
        p.drawLine(QPointF(24, 22), QPointF(24, 33))
        p.drawPoint(QPointF(24, 15.5))

    @staticmethod
    def _draw_exit(p: QPainter) -> None:
        """An arrow leaving through a door."""
        p.drawPolyline(
            QPolygonF([QPointF(21, 8), QPointF(9, 8), QPointF(9, 40), QPointF(21, 40)])
        )
        p.drawLine(QPointF(19, 24), QPointF(40, 24))
        p.drawPolyline(QPolygonF([QPointF(32, 16), QPointF(40, 24), QPointF(32, 32)]))

    def _draw_sliders(self, p: QPainter) -> None:
        """Three sliders at different settings."""
        p.setBrush(self._ink)
        for y, knob in ((12, 31), (24, 17), (36, 28)):
            p.drawLine(QPointF(8, y), QPointF(40, y))
            p.drawEllipse(QPointF(knob, y), 3, 3)

    @staticmethod
    def _draw_keyboard(p: QPainter) -> None:
        """A keyboard: two keys' rows and a space bar."""
        p.drawRoundedRect(QRectF(5, 12, 38, 25), 5, 5)
        for x in (13, 20.5, 28, 35.5):
            p.drawPoint(QPointF(x, 20))
        p.drawLine(QPointF(16, 29), QPointF(32, 29))

    @staticmethod
    def _draw_pointer_click(p: QPainter) -> None:
        """A pointer with the rays of a click."""
        p.drawPolygon(
            QPolygonF(
                [QPointF(20, 20), QPointF(41, 27), QPointF(31, 31), QPointF(27, 41)]
            )
        )
        for start, end in (
            ((16, 6), (17, 11)),
            ((6, 16), (11, 17)),
            ((8, 8), (12, 12)),
        ):
            p.drawLine(QPointF(*start), QPointF(*end))

    @staticmethod
    def _draw_pencil(p: QPainter) -> None:
        """A pencil."""
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(33, 7),
                    QPointF(41, 15),
                    QPointF(17, 39),
                    QPointF(7, 41),
                    QPointF(9, 31),
                ]
            )
        )
        p.drawLine(QPointF(27, 13), QPointF(35, 21))

    def _draw_copy(self, p: QPainter) -> None:
        """Two stacked pages; the back one shows only its exposed edges."""
        p.drawPolyline(
            QPolygonF(
                [
                    QPointF(16, 10),
                    QPointF(16, 6),
                    QPointF(40, 6),
                    QPointF(40, 30),
                    QPointF(36, 30),
                ]
            )
        )
        p.drawRoundedRect(QRectF(8, 14, 26, 28), 3, 3)

    def _draw_gear(self, p: QPainter) -> None:
        """A cog: one outline with six broad, flat-topped teeth and a hub hole.

        Broad teeth joined into a single outline read as a cog; thin spokes
        around a ring read as a sun.
        """
        outline = QPolygonF()
        for tooth in range(GEAR_TEETH):
            center = tooth * 360 / GEAR_TEETH
            for angle, radius in (
                (center - GEAR_ROOT_HALF_ANGLE, GEAR_ROOT_RADIUS),
                (center - GEAR_TIP_HALF_ANGLE, GEAR_TIP_RADIUS),
                (center + GEAR_TIP_HALF_ANGLE, GEAR_TIP_RADIUS),
                (center + GEAR_ROOT_HALF_ANGLE, GEAR_ROOT_RADIUS),
            ):
                outline.append(_polar(angle, radius))
        p.drawPolygon(outline)
        p.drawEllipse(QPointF(SIZE / 2, SIZE / 2), 6, 6)


def _polar(degrees: float, radius: float) -> QPointF:
    """Return the icon point ``radius`` from the center at ``degrees``."""
    rad = math.radians(degrees)
    return QPointF(SIZE / 2 + radius * math.sin(rad), SIZE / 2 - radius * math.cos(rad))
