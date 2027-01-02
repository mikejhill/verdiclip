"""The zoomable, scrollable canvas that displays and edits a document."""

from __future__ import annotations

import math
from typing import Final, override

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QContextMenuEvent,
    QCursor,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
    QTouchEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QAbstractScrollArea, QWidget

from verdiclip.design import MARK
from verdiclip.document.annotations import (
    Annotation,
    HandleRole,
    LabeledBox,
    ObfuscateShape,
    TextNote,
    Turnable,
)
from verdiclip.editor.chrome import ChromeStyle
from verdiclip.editor.icons import cached_pixmap
from verdiclip.editor.inline_editors import InlineEditors
from verdiclip.editor.rotation_grip import GripPlace
from verdiclip.editor.session import EditorSession, ToolId
from verdiclip.editor.tools import CursorKind, Pointer, Tool
from verdiclip.editor.touch import CanvasTouch
from verdiclip.geometry import Point, Rect
from verdiclip.platform.touch_keyboard import touch_keyboard
from verdiclip.render.renderer import QtConvert, Renderer
from verdiclip.touch.action_bar import ActionBar, BarAction
from verdiclip.touch.contact import TOUCH_HANDLE_PX, TOUCH_SETTLE_MS, from_finger

MIN_ZOOM: Final = 0.1
MAX_ZOOM: Final = 16.0
ZOOM_STEP: Final = 1.25
# Above this many screen pixels per image pixel, show hard pixel edges for
# inspection even when the scale isn't a whole number
PIXEL_GRID_SCALE: Final = 3.0


def smooth_pixmap_scale(device_scale: float) -> bool:
    """Return whether to interpolate an image drawn at ``device_scale``.

    Whole-number scales map each image pixel onto a block of screen pixels, so
    nearest-neighbor stays sharp. Fractional scales below the pixel-grid level
    would make some image pixels one screen pixel wider than others, which
    turns text uneven and jagged, so those interpolate instead.
    """
    if device_scale >= PIXEL_GRID_SCALE:
        return False
    return not math.isclose(device_scale, round(device_scale), abs_tol=1e-3)


def nearest(value: float) -> int:
    """Return the nearest whole number, with halves always going up.

    ``round`` sends halves to the even neighbor, so a span from 0.5 to 1.5 would
    come out two wide instead of one.
    """
    return math.floor(value + 0.5)


HIT_TOLERANCE_PX: Final = 5.0
HANDLE_SIZE_PX: Final = 8.0
GRIP_SIZE_PX: Final = 18.0
KEYBOARD_POLL_MS: Final = 200
KEYBOARD_GAP: Final = 12
TOUCH_TOLERANCE_PX: Final = 10.0  # Handles reach twice this: a 40 px target
FIT_MARGIN_PX: Final = 24
# Growth of each layer of the soft shadow that lifts the image off the backdrop
SHADOW_SPREADS: Final = (18, 14, 11, 9, 7, 5, 4, 3)
SHADOW_LAYER: Final = QColor(0, 0, 0, 6)
FRAME_FILL: Final = QColor(MARK.red(), MARK.green(), MARK.blue(), 30)
CHECKER_LIGHT: Final = QColor(204, 204, 204)
CHECKER_DARK: Final = QColor(153, 153, 153)

CURSORS: Final[dict[CursorKind, Qt.CursorShape]] = {
    CursorKind.ARROW: Qt.CursorShape.ArrowCursor,
    CursorKind.CROSS: Qt.CursorShape.CrossCursor,
    CursorKind.MOVE: Qt.CursorShape.SizeAllCursor,
    CursorKind.IBEAM: Qt.CursorShape.IBeamCursor,
    CursorKind.POINT: Qt.CursorShape.PointingHandCursor,
    CursorKind.RESIZE_H: Qt.CursorShape.SizeHorCursor,
    CursorKind.RESIZE_V: Qt.CursorShape.SizeVerCursor,
    CursorKind.RESIZE_FDIAG: Qt.CursorShape.SizeFDiagCursor,
    CursorKind.RESIZE_BDIAG: Qt.CursorShape.SizeBDiagCursor,
}


class TurnArrow:
    """The arrow bent round in a circle on the rotation grip and its cursor."""

    SIZE: Final = 24

    @staticmethod
    def draw(painter: QPainter, center: QPointF, radius: float, pen: QPen) -> None:
        """Draw most of a circle, clockwise, ending in an arrowhead."""
        circle = QRectF(
            center.x() - radius, center.y() - radius, 2 * radius, 2 * radius
        )
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        path.arcMoveTo(circle, 40)
        path.arcTo(circle, 40, 280)  # Qt counts angles counterclockwise
        painter.drawPath(path)
        tip = path.pointAtPercent(0)
        barb = radius * 0.9
        painter.drawPolyline([tip + QPointF(0, -barb), tip, tip + QPointF(-barb, 0)])

    @staticmethod
    def cursor() -> QCursor:
        """Return the pointer shown over the grip, outlined to show on any image."""

        def draw(painter: QPainter) -> None:
            middle = QPointF(TurnArrow.SIZE / 2, TurnArrow.SIZE / 2)
            for color, width in (
                (Qt.GlobalColor.white, 4.5),
                (Qt.GlobalColor.black, 2),
            ):
                TurnArrow.draw(painter, middle, 7, QPen(QColor(color), width))

        return QCursor(cached_pixmap("cursor-turn", TurnArrow.SIZE, draw))


def cursor_for(kind: CursorKind) -> QCursor:
    """Return the Qt cursor for what a tool asks for."""
    if kind is CursorKind.ROTATE:
        return TurnArrow.cursor()
    return QCursor(CURSORS[kind])


class CanvasView(QAbstractScrollArea):
    """Displays the document through the renderer and routes input to the tool."""

    zoom_changed = Signal(float)
    cursor_moved = Signal(object)  # Point in image coordinates, or None
    escape_unhandled = Signal()
    enter_unhandled = Signal()
    # Whether a mark is there, global position, whether a finger asked
    menu_requested = Signal(bool, object, bool)

    def __init__(
        self, session: EditorSession, renderer: Renderer, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._session = session
        self._renderer = renderer
        self._tool: Tool | None = None
        self._zoom = 1.0
        self._pixmap = QPixmap.fromImage(session.document.image)
        self._pixmap_key = session.document.image.cacheKey()
        self._reduced: tuple[float, QPixmap] | None = None
        self._pan_anchor: QPointF | None = None
        self._gesture = False
        self._space_held = False
        self._editors = InlineEditors(self, session)
        self._touch = CanvasTouch(self)
        self._touched = False  # The last input was a finger: draw larger handles
        self._crop_bar = ActionBar(self.viewport())
        self._crop_bar.set_actions(
            [
                BarAction("Cancel", self._cancel_frame),
                BarAction("Apply", self._apply_frame, primary=True),
            ]
        )
        self._on_bar = False
        self._pinch: tuple[Point, QPointF] | None = None  # What stays where
        self._pan_rest = QPointF()  # Less than a pixel, still to scroll
        self._lift = 0  # How far the image is raised above the touch keyboard
        self._keyboard_timer = QTimer(self)
        self._keyboard_timer.setInterval(KEYBOARD_POLL_MS)
        self._keyboard_timer.timeout.connect(self._avoid_keyboard)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents)
        # Qt's own two-finger pan would scroll a second time
        self.viewport().ungrabGesture(Qt.GestureType.PanGesture)
        self._backdrop = ChromeStyle(self.palette()).backdrop
        self.viewport().setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        session.document.subscribe(self._on_document_changed)
        session.selection.subscribe(self.refresh)

    # Properties

    def suspend(self) -> None:
        """Finish typing and abandon transient input without undoing edits."""
        self._editors.commit()
        if self._tool is not None:
            self._tool.deactivate()
        self._touch.reset()
        self._pan_anchor = None
        self._space_held = False
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self.refresh()

    def dispose(self) -> None:
        """Release bound model methods before destroying the canvas."""
        self._session.document.unsubscribe(self._on_document_changed)
        self._session.selection.unsubscribe(self.refresh)

    def center_on(self, point: Point) -> None:
        """Restore an image-space center, clamped by the live scroll ranges."""
        position = self.to_view(point)
        center = self.viewport().rect().center()
        horizontal, vertical = self.horizontalScrollBar(), self.verticalScrollBar()
        horizontal.setValue(horizontal.value() + round(position.x() - center.x()))
        vertical.setValue(vertical.value() + round(position.y() - center.y()))

    @property
    def zoom(self) -> float:
        """Return the zoom factor (1.0 = 100%)."""
        return self._zoom

    @property
    def tool(self) -> Tool | None:
        """Return the active tool."""
        return self._tool

    @property
    def gesture_active(self) -> bool:
        """True while a tool drag is under way (left button or finger held).

        The live button state guards against a release that never arrived
        (e.g. a grab lost to another window), which would otherwise leave the
        page busy for automation forever.
        """
        held = QGuiApplication.mouseButtons() & Qt.MouseButton.LeftButton
        return self._touch.acting or (self._gesture and bool(held))

    @property
    def editors(self) -> InlineEditors:
        """Return the inline text and counter editors."""
        return self._editors

    @property
    def tolerance(self) -> float:
        """Return the mouse's hit tolerance in image pixels at the current zoom."""
        return self._reach(touch=False)

    # Tool

    def set_tool(self, tool: Tool) -> None:
        """Make ``tool`` active, deselecting if that changes the tool.

        The style bar shows the selection's options before the tool's, so a
        selection kept here would hide the options of the tool just chosen.
        """
        previous = self._tool
        if previous is not None:
            previous.deactivate()
        # Finishing typed text selects it, so this comes before deselecting
        self._editors.commit()
        self._tool = tool
        if previous is not None and previous is not tool:
            self._session.selection.clear()
        self.viewport().setCursor(cursor_for(tool.cursor(Pointer(Point(-1e9, -1e9)))))
        self.refresh()

    # Coordinates

    def origin(self) -> QPointF:
        """Return where the crop's top-left corner sits in the viewport.

        Centering snaps to whole pixels so 100% zoom stays pixel-crisp.
        """
        crop = self._session.document.crop
        content_w = crop.width * self._zoom
        content_h = crop.height * self._zoom
        vp = self.viewport()
        x = (
            (vp.width() - content_w) // 2
            if content_w < vp.width()
            else -self.horizontalScrollBar().value()
        )
        y = (
            (vp.height() - content_h) // 2
            if content_h < vp.height()
            else -self.verticalScrollBar().value()
        )
        return QPointF(x, y - self._lift)

    def to_view(self, point: Point) -> QPointF:
        """Map image coordinates to viewport coordinates."""
        crop = self._session.document.crop
        o = self.origin()
        return QPointF(
            o.x() + (point.x - crop.x) * self._zoom,
            o.y() + (point.y - crop.y) * self._zoom,
        )

    def to_image(self, pos: QPointF) -> Point:
        """Map viewport coordinates to image coordinates."""
        crop = self._session.document.crop
        o = self.origin()
        return Point(
            crop.x + (pos.x() - o.x()) / self._zoom,
            crop.y + (pos.y() - o.y()) / self._zoom,
        )

    def rect_to_view(self, rect: Rect) -> QRectF:
        """Map an image rectangle to the viewport."""
        top_left = self.to_view(rect.top_left)
        return QRectF(
            top_left.x(),
            top_left.y(),
            rect.width * self._zoom,
            rect.height * self._zoom,
        )

    # Zoom

    def set_zoom(self, zoom: float, anchor: QPointF | None = None) -> None:
        """Zoom to ``zoom``, keeping the image point under ``anchor`` fixed."""
        zoom = min(MAX_ZOOM, max(MIN_ZOOM, zoom))
        if math.isclose(zoom, self._zoom):
            return
        vp_center = QPointF(self.viewport().width() / 2, self.viewport().height() / 2)
        anchor_view = anchor if anchor is not None else vp_center
        fixed = self.to_image(anchor_view)
        self._zoom = zoom
        self._update_scrollbars()
        drift = self.to_view(fixed) - anchor_view
        self.horizontalScrollBar().setValue(
            self.horizontalScrollBar().value() + round(drift.x())
        )
        self.verticalScrollBar().setValue(
            self.verticalScrollBar().value() + round(drift.y())
        )
        self._editors.reposition()
        self.zoom_changed.emit(self._zoom)
        self.refresh()

    def zoom_in(self) -> None:
        """Zoom in one step around the viewport center."""
        self.set_zoom(self._zoom * ZOOM_STEP)

    def zoom_out(self) -> None:
        """Zoom out one step around the viewport center."""
        self.set_zoom(self._zoom / ZOOM_STEP)

    def zoom_actual(self) -> None:
        """Zoom to 100%."""
        self.set_zoom(1.0)

    def zoom_fit(self) -> None:
        """Zoom so the whole visible image fits the viewport."""
        self.set_zoom(self.fit_zoom())

    def fit_zoom(self) -> float:
        """Return the zoom at which the visible image fits the viewport."""
        crop = self._session.document.crop
        vp = self.viewport()
        avail_w = max(1, vp.width() - FIT_MARGIN_PX)
        avail_h = max(1, vp.height() - FIT_MARGIN_PX)
        return min(avail_w / crop.width, avail_h / crop.height)

    def show_initial(self) -> None:
        """Show at 100%, or fit if larger than the viewport (UX-CAP-11)."""
        self._update_scrollbars()
        if self.fit_zoom() < 1.0:
            self.zoom_fit()

    def refresh(self) -> None:
        """Repaint the viewport and keep the crop buttons beside the frame."""
        self.viewport().update()
        self._place_crop_bar()
        if self._touched and self._editors.is_open:
            self._watch_keyboard()

    # Painting

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Paint backdrop, image, annotations, tool preview, and selection UI."""
        del event
        painter = QPainter(self.viewport())
        try:
            painter.fillRect(self.viewport().rect(), self._backdrop)
            self._paint_document(painter)
            self._paint_overlays(painter)
        finally:
            painter.end()

    @staticmethod
    def _paint_shadow(painter: QPainter, image: QRectF) -> None:
        """Shade the backdrop around ``image``, and never the pixels under it."""
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for spread in SHADOW_SPREADS:
            ring = QPainterPath()
            ring.addRoundedRect(
                image.adjusted(-spread, 3 - spread, spread, 3 + spread), spread, spread
            )
            ring.addRect(image)  # Odd-even filling leaves this part out
            painter.fillPath(ring, SHADOW_LAYER)
        painter.restore()

    def _paint_document(self, painter: QPainter) -> None:
        """Paint the cropped image with annotations in image coordinates."""
        doc = self._session.document
        crop = doc.crop
        area = self._on_screen_pixels(painter, crop)
        self._paint_shadow(painter, area)
        painter.fillRect(area, self._checker_brush())
        painter.save()
        painter.setClipRect(area)
        size = self._pixmap.size()
        target = self._on_screen_pixels(
            painter, Rect(0, 0, size.width(), size.height())
        )
        self._paint_pixmap(painter, target)
        # Stretch the annotations with the image so they stay on its pixels
        painter.translate(target.topLeft())
        painter.scale(target.width() / size.width(), target.height() / size.height())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        shown = self._displayed(doc.visible_annotations)
        self._renderer.paint_all(painter, doc.image, shown)
        if self._tool is not None:
            self._renderer.paint_all(painter, doc.image, self._tool.preview)
        painter.restore()

    def _on_screen_pixels(self, painter: QPainter, rect: Rect) -> QRectF:
        """Map an image rectangle to the viewport, ending on whole screen pixels.

        An edge partway through a screen pixel would let the checkerboard show
        through it as a thin line (UX-NAV-09). Every rectangle is measured from
        the image's own corner, so edges that match in the image match here.
        """
        crop = self._session.document.crop
        to_screen = painter.deviceTransform()
        scale = self._zoom * to_screen.m11()
        corner = to_screen.map(self.origin())
        across = self._pixmap.width()
        down = self._pixmap.height()
        shown_across = max(1, nearest(across * scale))
        shown_down = max(1, nearest(down * scale))
        # Rounding the image's size changes its scale a little; use the result,
        # or a crop would end beside the pixel column it ends at in the image
        scale_x, scale_y = shown_across / across, shown_down / down

        def start(of: Rect) -> tuple[int, int]:
            # A sliver at the far edge gets a pixel too, and one inside the image
            return (
                min(nearest(of.x * scale_x), shown_across - 1),
                min(nearest(of.y * scale_y), shown_down - 1),
            )

        x, y = start(rect)
        crop_x, crop_y = start(crop)
        left = nearest(corner.x()) - crop_x
        top = nearest(corner.y()) - crop_y
        width = max(1, nearest((rect.x + rect.width) * scale_x) - x)
        height = max(1, nearest((rect.y + rect.height) * scale_y) - y)
        from_screen, _ = to_screen.inverted()
        return from_screen.mapRect(QRectF(left + x, top + y, width, height))

    def _paint_pixmap(self, painter: QPainter, target: QRectF) -> None:
        """Draw the image: sharp at whole scales, else smooth (UX-NAV-07)."""
        device_scale = self._zoom * painter.deviceTransform().m11()
        smooth = smooth_pixmap_scale(device_scale)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
        source = self._pixmap
        if device_scale >= 1.0 or self._pinch is not None:  # No time while zooming
            painter.drawPixmap(target, source, QRectF(source.rect()))
            return
        # Bilinear sampling skips source pixels when shrinking, so text breaks
        # up; draw an area-averaged copy at the screen size instead
        reduced = self._reduced_pixmap(device_scale)
        painter.drawPixmap(target, reduced, QRectF(reduced.rect()))

    def _reduced_pixmap(self, device_scale: float) -> QPixmap:
        """Return the base image area-averaged to ``device_scale``, cached."""
        if self._reduced is not None and math.isclose(self._reduced[0], device_scale):
            return self._reduced[1]
        source = self._pixmap
        reduced = source.scaled(
            max(1, nearest(source.width() * device_scale)),
            max(1, nearest(source.height() * device_scale)),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._reduced = (device_scale, reduced)
        return reduced

    def _displayed(self, annotations: tuple[Annotation, ...]) -> list[Annotation]:
        """Return what to draw: the edited item is hidden, or just its label."""
        editing = self._editors.editing_id
        new_box = self._editors.new_box
        if new_box is not None:
            return [*annotations, new_box]
        if editing is None:
            return list(annotations)
        shown: list[Annotation] = []
        for annotation in annotations:
            if annotation.id != editing:
                shown.append(annotation)
                continue
            if isinstance(annotation, Turnable):
                # Typing is level, so its box is too until the text is done
                annotation = annotation.with_angle(0)  # noqa: PLW2901
            if isinstance(annotation, LabeledBox):
                shown.append(annotation.with_text(""))
            elif isinstance(annotation, TextNote) and not annotation.auto_fit:
                shown.append(annotation.with_text("", annotation.rect))
        return shown

    def _paint_overlays(self, painter: QPainter) -> None:
        """Paint the tool frame, selection outlines, and handles in view space."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, on=False)
        frame = self._tool.frame if self._tool is not None else None
        if frame is not None:
            self._paint_frame(painter, frame)
        preview = self._tool.preview if self._tool is not None else ()
        for annotation in preview:
            if isinstance(annotation, ObfuscateShape):
                self._paint_outline(painter, annotation)
        selected = [self._leveled(a) for a in self._session.selected()]
        for annotation in selected:
            # A lone line or arrow is clearer with just its endpoint handles
            if len(selected) == 1 and HandleRole.START in annotation.handles():
                continue
            self._paint_outline(painter, annotation)
        if len(selected) == 1 and not self._turned_while_typing(selected[0].id):
            self._paint_handles(painter, selected[0])

    def _paint_frame(self, painter: QPainter, frame: Rect) -> None:
        """Paint a rubber band or crop frame, dimming outside it for crops."""
        frame_view = self.rect_to_view(frame)
        dims = self._tool is not None and self._tool.dims_outside_frame
        if dims:
            crop_view = self._on_screen_pixels(painter, self._session.document.crop)
            painter.save()
            painter.setClipRect(crop_view)
            for part in self._outside(crop_view, frame_view):
                painter.fillRect(part, QColor(0, 0, 0, 120))
            painter.restore()
        self._dash(painter, frame_view)
        painter.setPen(Qt.PenStyle.NoPen)
        if dims:
            painter.setBrush(Qt.BrushStyle.NoBrush)
        else:
            painter.setBrush(FRAME_FILL)
        painter.drawRect(frame_view)

    @staticmethod
    def _outside(outer: QRectF, inner: QRectF) -> list[QRectF]:
        """Return up to four rectangles covering ``outer`` minus ``inner``."""
        return [
            QRectF(outer.left(), outer.top(), outer.width(), inner.top() - outer.top()),
            QRectF(
                outer.left(),
                inner.bottom(),
                outer.width(),
                outer.bottom() - inner.bottom(),
            ),
            QRectF(
                outer.left(), inner.top(), inner.left() - outer.left(), inner.height()
            ),
            QRectF(
                inner.right(),
                inner.top(),
                outer.right() - inner.right(),
                inner.height(),
            ),
        ]

    def _paint_outline(self, painter: QPainter, annotation: Annotation) -> None:
        """Paint a dashed selection outline around ``annotation``."""
        if not isinstance(annotation, Turnable) or annotation.angle == 0:
            area = self.rect_to_view(annotation.bounds)
            self._dash(painter, area.adjusted(-2, -2, 2, 2))
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QtConvert.to_point(self.to_view(annotation.frame.center))
        Renderer.turn(painter, center, annotation.angle)
        area = self.rect_to_view(annotation.upright_bounds)
        self._dash(painter, area.adjusted(-2, -2, 2, 2))
        painter.restore()

    def _leveled(self, annotation: Annotation) -> Annotation:
        """Return ``annotation``, level while its text is being typed."""
        if self._turned_while_typing(annotation.id) and isinstance(
            annotation, Turnable
        ):
            return annotation.with_angle(0)
        return annotation

    def _turned_while_typing(self, annotation_id: str) -> bool:
        """Return True for a turned annotation whose text is being typed.

        It shows level then, so its handles aren't where they will be.
        """
        if self._editors.editing_id != annotation_id:
            return False
        found = self._session.document.find(annotation_id)
        return isinstance(found, Turnable) and found.angle != 0

    @staticmethod
    def _dash(painter: QPainter, rect: QRectF) -> None:
        """Outline ``rect`` in dashes with light gaps, to show on any image."""
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 190), 1))
        painter.drawRect(rect)
        painter.setPen(QPen(MARK, 1, Qt.PenStyle.DashLine))
        painter.drawRect(rect)

    def _paint_handles(self, painter: QPainter, annotation: Annotation) -> None:
        """Paint the grab handles of the single selected annotation."""
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(MARK, 1.5))
        painter.setBrush(QBrush(Qt.GlobalColor.white))
        size = TOUCH_HANDLE_PX if self._touched else HANDLE_SIZE_PX
        half = size / 2
        self._paint_grip(painter, annotation)
        for pos in annotation.handles().values():
            center = self.to_view(pos)
            painter.drawEllipse(center, half, half)
        painter.restore()

    def _paint_grip(self, painter: QPainter, annotation: Annotation) -> None:
        """Paint the grip that turns ``annotation``, on a stem from its outline."""
        handles = self._tool.handles if self._tool is not None else None
        if handles is None or not isinstance(annotation, Turnable):
            return
        scale = 1 / self._zoom
        place = handles.turning or GripPlace.choose(annotation, scale, self._view())
        edge, grip = (self.to_view(p) for p in place.points(annotation, scale))
        painter.drawLine(edge, grip)
        size = max(GRIP_SIZE_PX, TOUCH_HANDLE_PX if self._touched else 0)
        painter.drawEllipse(grip, size / 2, size / 2)
        painter.save()
        TurnArrow.draw(painter, grip, size / 4, QPen(MARK, 1.5))
        painter.restore()

    def _view(self) -> Rect:
        """Return the part of the image plane the viewport shows."""
        size = self.viewport().size()
        return Rect.from_points(
            self.to_image(QPointF(0, 0)),
            self.to_image(QPointF(size.width(), size.height())),
        )

    @staticmethod
    def _checker_brush() -> QBrush:
        """Return a checkerboard brush for transparent areas."""
        tile = QImage(16, 16, QImage.Format.Format_RGB32)
        tile.fill(CHECKER_LIGHT)
        painter = QPainter(tile)
        painter.fillRect(0, 0, 8, 8, CHECKER_DARK)
        painter.fillRect(8, 8, 8, 8, CHECKER_DARK)
        painter.end()
        return QBrush(tile)

    # Input

    def _pointer(self, event: QMouseEvent) -> Pointer:
        """Build a Pointer from a mouse event."""
        mods = event.modifiers()
        return Pointer(
            pos=self.to_image(event.position()),
            shift=bool(mods & Qt.KeyboardModifier.ShiftModifier),
            ctrl=bool(mods & Qt.KeyboardModifier.ControlModifier),
            tolerance=self.tolerance,
            scale=1 / self._zoom,
            view=self._view(),
        )

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Pan with middle button or Space+left; otherwise forward to the tool."""
        if from_finger(event):
            return
        self._use_mouse()
        self.setFocus()
        button = event.button()
        panning = button == Qt.MouseButton.MiddleButton or (
            button == Qt.MouseButton.LeftButton and self._space_held
        )
        if panning:
            self._pan_anchor = event.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if button != Qt.MouseButton.LeftButton or self._tool is None:
            return
        self._editors.commit()
        self._gesture = True
        self._tool.press(self._pointer(event))
        self.refresh()

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Pan, drag with the tool, or update the hover cursor."""
        if from_finger(event):
            return
        self._use_mouse()
        pointer = self._pointer(event)
        self.cursor_moved.emit(pointer.pos)
        if self._pan_anchor is not None:
            delta = event.position() - self._pan_anchor
            self._pan_anchor = event.position()
            h, v = self.horizontalScrollBar(), self.verticalScrollBar()
            h.setValue(h.value() - round(delta.x()))
            v.setValue(v.value() - round(delta.y()))
            return
        if self._tool is None:
            return
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._tool.move(pointer)
            self.refresh()
        else:
            cursor = (
                QCursor(Qt.CursorShape.OpenHandCursor)
                if self._space_held
                else cursor_for(self._tool.cursor(pointer))
            )
            self.viewport().setCursor(cursor)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Finish panning or the tool gesture; a right-click opens the menu."""
        if from_finger(event):
            return
        if event.button() == Qt.MouseButton.RightButton:
            if not self.gesture_active:
                self._request_menu(event.position(), by_touch=False)
            return
        if self._pan_anchor is not None:
            self._pan_anchor = None
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._gesture = False
        if event.button() == Qt.MouseButton.LeftButton and self._tool is not None:
            self._tool.release(self._pointer(event))
            self.refresh()

    @override
    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Forward double-clicks to the tool."""
        if from_finger(event):
            return
        if event.button() == Qt.MouseButton.LeftButton and self._tool is not None:
            self._tool.double_click(self._pointer(event))
            self.refresh()

    @override
    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        """Open the menu from the keyboard; the mouse and fingers open it on lift."""
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            selected = self._session.selected()
            at = (
                self.to_view(selected[0].bounds.center)
                if selected
                else QPointF(self.viewport().rect().center())
            )
            self._show_menu(at, on_mark=bool(selected), by_touch=False)
        event.accept()

    def _request_menu(self, pos: QPointF, *, by_touch: bool) -> None:
        """Select the mark at ``pos``, if any, and offer its commands."""
        self._editors.commit()
        hit = self._session.document.annotation_at(
            self.to_image(pos), self._reach(touch=by_touch)
        )
        if hit is not None and hit.id not in self._session.selection:
            self._session.selection.set([hit.id])
        self._show_menu(pos, on_mark=hit is not None, by_touch=by_touch)

    def _show_menu(self, pos: QPointF, *, on_mark: bool, by_touch: bool) -> None:
        """Ask the window for its menu at viewport ``pos``."""
        at: QPoint = self.viewport().mapToGlobal(pos.toPoint())
        self.menu_requested.emit(on_mark, at, by_touch)

    # Touch

    @override
    def viewportEvent(self, event: QEvent) -> bool:
        """Take touches on the image; the text editors over it keep theirs."""
        if not isinstance(event, QTouchEvent):
            return super().viewportEvent(event)
        points = event.points()
        if event.type() == QEvent.Type.TouchBegin and points:
            at = points[0].position().toPoint()
            self._on_bar = self._crop_bar.finger_down(at)
            if not self._on_bar and self.viewport().childAt(at) is not None:
                event.ignore()  # Windows' repeated mouse events reach the editor
                return True
            self._touched = True
        if self._on_bar:
            self._touch_bar(event)
        else:
            self._touch.handle(event)
            self.refresh()
        event.accept()
        return True

    def _touch_bar(self, event: QTouchEvent) -> None:
        """Press a crop button when the finger lifts on it."""
        points = event.points()
        at = points[0].position().toPoint() if points else QPoint(-1, -1)
        if event.type() == QEvent.Type.TouchUpdate:
            self._crop_bar.finger_moved(at)
        elif event.type() != QEvent.Type.TouchBegin:
            self._on_bar = False
            ended = event.type() == QEvent.Type.TouchEnd
            button = self._crop_bar.finger_up(at if ended else QPoint(-1, -1))
            if button is not None:
                button.click()

    def _use_mouse(self) -> None:
        """Return to mouse-sized handles."""
        if self._touched and not self._touch.down:
            self._touched = False
            self.refresh()

    def _reach(self, *, touch: bool) -> float:
        """Return the hit tolerance in image pixels."""
        return (TOUCH_TOLERANCE_PX if touch else HIT_TOLERANCE_PX) / self._zoom

    def _finger_pointer(self, pos: QPointF) -> Pointer:
        """Build a Pointer from a finger's position."""
        at = self.to_image(pos)
        self.cursor_moved.emit(at)
        return Pointer(
            pos=at,
            tolerance=self._reach(touch=True),
            touch=True,
            scale=1 / self._zoom,
            view=self._view(),
        )

    @property
    def finger_draws(self) -> bool:
        """True if the active tool does something with a drag."""
        return self._tool is not None and self._tool.drags

    def finger_press(self, pos: QPointF) -> None:
        """Start the tool's gesture."""
        self.setFocus()
        self._editors.commit()
        if self._tool is not None:
            self._tool.press(self._finger_pointer(pos))

    def finger_move(self, pos: QPointF) -> None:
        """Continue the tool's gesture."""
        if self._tool is not None:
            self._tool.move(self._finger_pointer(pos))

    def finger_release(self, pos: QPointF) -> None:
        """Finish the tool's gesture."""
        if self._tool is not None:
            self._tool.release(self._finger_pointer(pos))

    def finger_cancel(self) -> None:
        """Abandon the tool's gesture: a move already applied stays (Ctrl+Z)."""
        if self._tool is not None:
            self._tool.cancel()

    def finger_double_tap(self, pos: QPointF) -> None:
        """Edit what was double-tapped, as a double-click does."""
        if self._tool is not None:
            pointer = self._finger_pointer(pos)
            self._tool.double_click(pointer)
            self._tool.release(pointer)

    def finger_hold(self, pos: QPointF) -> None:
        """Open the menu once Windows' repeated right-click has passed."""
        QTimer.singleShot(
            TOUCH_SETTLE_MS, self, lambda: self._request_menu(pos, by_touch=True)
        )

    def hold_point(self, point: Point, pos: QPointF, zoom: float) -> None:
        """Zoom to ``zoom`` and scroll so image ``point`` shows at ``pos``."""
        self.set_zoom(zoom, pos)
        drift = self.to_view(point) - pos
        h, v = self.horizontalScrollBar(), self.verticalScrollBar()
        h.setValue(h.value() + round(drift.x()))
        v.setValue(v.value() + round(drift.y()))

    # Touchpad

    @property
    def takes_gestures(self) -> bool:
        """True if two fingers on the touchpad now would move the image.

        With a key held they turn the wheel, which knows what the keys mean, and
        a text editor under the pointer scrolls itself.
        """
        at = self.viewport().mapFromGlobal(QCursor.pos())
        return (
            self.viewport().rect().contains(at)
            and self.viewport().childAt(at) is None
            and not self.busy
            and QGuiApplication.queryKeyboardModifiers()
            == Qt.KeyboardModifier.NoModifier
        )

    @property
    def busy(self) -> bool:
        """True while a drag or a finger holds the image, which stops a glide."""
        return self.gesture_active or self._touch.down or self._pan_anchor is not None

    def pan_by(self, x: float, y: float) -> None:
        """Move the image by screen pixels, saving up fractions."""
        ratio = self.viewport().devicePixelRatioF()
        due = self._pan_rest + QPointF(x, y) / ratio
        whole = due.toPoint()
        self._pan_rest = due - QPointF(whole)
        h, v = self.horizontalScrollBar(), self.verticalScrollBar()
        h.setValue(h.value() - whole.x())
        v.setValue(v.value() - whole.y())

    def pinch_by(self, factor: float) -> None:
        """Zoom, holding the image point the pointer was on when it began."""
        if self._pinch is None:
            at = self.viewport().mapFromGlobal(QPointF(QCursor.pos()))
            self._pinch = (self.to_image(at), at)
        self.hold_point(*self._pinch, self._zoom * factor)

    def pinch_ended(self) -> None:
        """Repaint at full quality."""
        self._pinch = None
        self.refresh()

    def _watch_keyboard(self) -> None:
        """Follow the touch keyboard until the text editor closes."""
        if not self._keyboard_timer.isActive():
            self._keyboard_timer.start()

    def _avoid_keyboard(self) -> None:
        """Raise the image so the touch keyboard does not cover the typing."""
        if self._touch.down:
            return  # Moving the image now would turn a tap into a drag
        typing = self._editors.typing_area()
        if typing is None:
            self._keyboard_timer.stop()
        lift = self._lift_for(typing)
        if lift != self._lift:
            self._lift = lift
            self._editors.reposition()
            self.refresh()

    def _lift_for(self, typing: tuple[QRect, int] | None) -> int:
        """Return how far to raise the image for the editor at ``typing``."""
        covered = self._keyboard_area() if typing is not None else None
        if typing is None or covered is None:
            return 0
        area, caret = typing
        area = area.translated(0, self._lift)  # Where it is without the lift
        if not covered.intersects(area):
            return 0  # Floating beside the text, or on another monitor
        room = covered.top() - KEYBOARD_GAP
        below = area.bottom()
        if below - room > area.top():
            below = caret + self._lift  # Too tall to clear: keep the typed line
        return max(0, below - room)

    def _keyboard_area(self) -> QRect | None:
        """Return what the touch keyboard covers, in the viewport."""
        covered = touch_keyboard().area()
        if covered is None:
            return None
        # Qt keeps a monitor's native corner and scales only distances from it
        corner = self.screen().geometry().topLeft()
        scale = self.screen().devicePixelRatio()
        top_left = QPoint(
            round(corner.x() + (covered.left - corner.x()) / scale),
            round(corner.y() + (covered.top - corner.y()) / scale),
        )
        size = QSize(round(covered.width / scale), round(covered.height / scale))
        return QRect(self.viewport().mapFromGlobal(top_left), size)

    def _place_crop_bar(self) -> None:
        """Offer Apply and Cancel beside a crop frame a finger has drawn."""
        tool = self._tool
        frame = tool.frame if tool is not None and tool.dims_outside_frame else None
        if frame is None or not self._touched or self._touch.down:
            self._crop_bar.hide()
            return
        beside = self.rect_to_view(frame).toAlignedRect()
        self._crop_bar.place(beside, self.viewport().rect())
        self._crop_bar.show()
        self._crop_bar.raise_()

    def _apply_frame(self) -> None:
        """Apply the crop, as Enter does."""
        if self._tool is not None:
            self._tool.confirm()
        self.refresh()

    def _cancel_frame(self) -> None:
        """Drop the crop frame, as Esc does."""
        if self._tool is not None:
            self._tool.cancel()
        self.refresh()

    @override
    def leaveEvent(self, event: QEvent) -> None:
        """Clear the status-bar position when the pointer leaves."""
        del event
        self.cursor_moved.emit(None)

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        """Ctrl zooms at the cursor, Shift scrolls horizontally, else scroll."""
        mods = event.modifiers()
        steps = event.angleDelta().y() / 120
        if mods & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom(self._zoom * (ZOOM_STEP**steps), event.position())
            event.accept()
            return
        if mods & Qt.KeyboardModifier.ShiftModifier:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - event.angleDelta().y())
            event.accept()
            return
        super().wheelEvent(event)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Handle Esc, Enter, arrow-key nudges, and Space panning."""
        key = event.key()
        if key == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            return
        if key == Qt.Key.Key_Escape:
            self.step_back()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._tool is None or not self._tool.confirm():
                self.enter_unhandled.emit()
            self.refresh()
            return
        if self._nudge(event):
            return
        super().keyPressEvent(event)

    @override
    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        """Leave Space panning mode."""
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            return
        super().keyReleaseEvent(event)

    def step_back(self) -> None:
        """Step one level toward rest: the Select tool with nothing selected.

        The tool abandons an unfinished gesture first (or, in Select, clears
        the selection). Otherwise a drawing tool is left for Select and the
        selection is cleared with it, so Esc never needs an extra press to
        deselect what was just drawn. See "Keyboard model" in the UX contract.
        """
        tool = self._tool
        if tool is not None and tool.cancel():
            self.refresh()
            return
        if tool is None or tool.tool_id is ToolId.SELECT:
            return
        self._session.selection.clear()
        self.escape_unhandled.emit()

    def _nudge(self, event: QKeyEvent) -> bool:
        """Move the selection with the arrow keys; return True if handled."""
        step = 10.0 if event.modifiers() & Qt.KeyboardModifier.ControlModifier else 1.0
        deltas = {
            Qt.Key.Key_Left: Point(-step, 0),
            Qt.Key.Key_Right: Point(step, 0),
            Qt.Key.Key_Up: Point(0, -step),
            Qt.Key.Key_Down: Point(0, step),
        }
        delta = deltas.get(Qt.Key(event.key()))
        if delta is None:
            return False
        return self._session.nudge_selected(delta)

    # Layout

    @override
    def changeEvent(self, event: QEvent) -> None:
        """Follow the theme: recolor the area around the image."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._backdrop = ChromeStyle(self.palette()).backdrop
            self.refresh()

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        """Keep scroll ranges in sync with the viewport size."""
        super().resizeEvent(event)
        self._update_scrollbars()
        self._editors.reposition()

    @override
    def scrollContentsBy(self, dx: int, dy: int) -> None:
        """Repaint and move inline editors when scrolled."""
        del dx, dy
        self._editors.reposition()
        self.refresh()

    def _update_scrollbars(self) -> None:
        """Set scroll ranges from the zoomed content size."""
        crop = self._session.document.crop
        vp = self.viewport()
        content_w = math.ceil(crop.width * self._zoom)
        content_h = math.ceil(crop.height * self._zoom)
        h, v = self.horizontalScrollBar(), self.verticalScrollBar()
        h.setRange(0, max(0, content_w - vp.width()))
        v.setRange(0, max(0, content_h - vp.height()))
        h.setPageStep(vp.width())
        v.setPageStep(vp.height())
        h.setSingleStep(24)
        v.setSingleStep(24)

    def _on_document_changed(self) -> None:
        """Re-layout after crops and repaint after any change."""
        image = self._session.document.image
        if image.cacheKey() != self._pixmap_key:
            # Rotate, flip, and resize replace the base pixels
            self._pixmap = QPixmap.fromImage(image)
            self._pixmap_key = image.cacheKey()
            self._reduced = None
        self._update_scrollbars()
        self._editors.reposition()
        self.refresh()
