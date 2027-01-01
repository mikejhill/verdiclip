"""Image scaling at each zoom: sharp at whole scales, smooth at fractional ones."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from verdiclip.document.annotations import RectangleShape
from verdiclip.document.document import Document, DocumentState
from verdiclip.document.style import TRANSPARENT, Color, Style
from verdiclip.editor import canvas as canvas_module
from verdiclip.editor.canvas import PIXEL_GRID_SCALE, smooth_pixmap_scale
from verdiclip.editor.factory import create_editor_window
from verdiclip.editor.session import EditorSession
from verdiclip.editor.window import EditorWindow
from verdiclip.geometry import Rect
from verdiclip.output.delivery import ImageDelivery
from verdiclip.settings import EditorSettings, OutputSettings

SIZE = 96


@pytest.mark.parametrize(
    ("scale", "smooth"),
    [
        (0.5, True),
        (1.0, False),
        (1.25, True),
        (1.3, True),
        (1.5, True),
        (2.0, False),
        (2.0004, False),
        (2.5, True),
        (PIXEL_GRID_SCALE - 0.01, True),
        (PIXEL_GRID_SCALE, False),
        (3.5, False),
        (16.0, False),
    ],
)
def test_smooth_only_at_fractional_scales_below_the_pixel_grid(
    scale: float, *, smooth: bool
) -> None:
    """Hard edges at whole scales and from the pixel-grid level up."""
    assert smooth_pixmap_scale(scale) is smooth


def _stripes(period: int = 2) -> QImage:
    """One-pixel black columns on white: the worst case for resampling."""
    image = QImage(SIZE, SIZE, QImage.Format.Format_RGB32)
    for x in range(SIZE):
        color = QColor("black") if x % period == period - 1 else QColor("white")
        for y in range(SIZE):
            image.setPixelColor(x, y, color)
    return image


def _open(qtbot: QtBot, image: QImage) -> EditorWindow:
    session = EditorSession(Document(image), EditorSettings())
    host = create_editor_window(session, ImageDelivery(OutputSettings()))
    qtbot.addWidget(host)
    host.resize(900, 700)
    host.show()
    qtbot.waitExposed(host)
    return host


@pytest.fixture
def window(qapp: QApplication, qtbot: QtBot) -> EditorWindow:
    """Return a shown editor holding one-pixel stripes."""
    del qapp
    return _open(qtbot, _stripes())


def _image_row(window: EditorWindow, zoom: float) -> list[int]:
    """Return grey levels across one row of the image as shown on screen."""
    canvas = window.canvas
    canvas.set_zoom(zoom)
    canvas.horizontalScrollBar().setValue(0)
    canvas.verticalScrollBar().setValue(0)
    shot = canvas.viewport().grab().toImage()
    ratio = shot.devicePixelRatio()
    origin = canvas.origin()
    left = round(origin.x() * ratio) + 2
    y = round((origin.y() + SIZE * zoom / 2) * ratio)
    width = int(SIZE * zoom * ratio) - 4
    return [QColor(shot.pixel(QPoint(left + i, y))).lightness() for i in range(width)]


def _mid_tones(row: list[int]) -> int:
    return sum(1 for level in row if 40 < level < 215)


def test_fractional_zoom_blends_instead_of_doubling_some_pixels(
    window: EditorWindow,
) -> None:
    """At 130% the stripes blend into grey instead of uneven hard columns."""
    row = _image_row(window, 1.3)
    assert _mid_tones(row) > len(row) // 4


@pytest.mark.parametrize("zoom", [1.0, 2.0, 4.0, 3.3])
def test_whole_and_large_zooms_keep_hard_pixel_edges(
    window: EditorWindow, zoom: float
) -> None:
    """Whole and inspection-level zooms show only pure black and white."""
    if window.canvas.viewport().devicePixelRatioF() != 1.0:
        pytest.skip("whole zoom levels are only whole screen scales at 100% DPI")
    assert _mid_tones(_image_row(window, zoom)) == 0


def test_zooming_out_averages_detail_instead_of_skipping_it(
    qapp: QApplication, qtbot: QtBot
) -> None:
    """Zoomed out, thin lines fade evenly instead of vanishing or doubling."""
    del qapp
    # Every fourth column is a thin line: each shown pixel should average one
    # line and three white columns, not land on a line or miss them all
    row = _image_row(_open(qtbot, _stripes(period=4)), 0.3)
    assert row
    assert max(row) - min(row) < 80


def test_reduced_copy_is_rebuilt_after_the_image_changes(
    window: EditorWindow,
) -> None:
    """Replacing the pixels drops the cached zoomed-out copy."""
    _image_row(window, 0.25)
    white = QImage(SIZE * 2, SIZE * 2, QImage.Format.Format_RGB32)
    white.fill(QColor("white"))
    document = window.session.document
    document.restore(DocumentState(white, Rect(0, 0, SIZE * 2, SIZE * 2), ()))
    row = _image_row(window, 0.25)
    assert all(level > 245 for level in row)


FILL = QColor(255, 0, 255)
CHECKER = QColor(0, 255, 0)  # Unlike the grey backdrop and its shadow
EDGE_ZOOMS = [0.33, 0.56, 0.78, 0.9, 1.0, 1.25, 1.37, 2.5, 3.3]


@pytest.fixture
def green_checker(monkeypatch: pytest.MonkeyPatch) -> None:
    """Paint the checkerboard in a color nothing else on the canvas has."""
    monkeypatch.setattr(canvas_module, "CHECKER_LIGHT", CHECKER)
    monkeypatch.setattr(canvas_module, "CHECKER_DARK", CHECKER)


def _is_stray(color: QColor) -> bool:
    """Return whether ``color`` has checkerboard or only part of the image in it."""
    tint = min(color.red(), color.blue()) - color.green()
    return color != FILL and abs(tint) > 8


def _stray_edge_pixels(window: EditorWindow) -> list[str]:
    """Return blended or checkerboard pixels on the lines through the image."""
    canvas = window.canvas
    # The whole window, so that the canvas sits at its real offset
    shot = window.grab().toImage()
    ratio = shot.devicePixelRatio()
    corner = canvas.viewport().mapTo(window, QPoint(0, 0))
    view = canvas.rect_to_view(window.session.document.crop)
    middle = view.center() + corner.toPointF()
    left, top = round(corner.x() * ratio), round(corner.y() * ratio)
    right = left + int(canvas.viewport().width() * ratio)
    bottom = top + int(canvas.viewport().height() * ratio)
    row, column = round(middle.y() * ratio), round(middle.x() * ratio)
    line = [QPoint(x, row) for x in range(left, right)]
    line += [QPoint(column, y) for y in range(top, bottom)]
    colors = [shot.pixelColor(point) for point in line]
    assert FILL in colors
    return [c.name() for c in colors if _is_stray(c)]


@pytest.mark.usefixtures("green_checker")
@pytest.mark.parametrize("zoom", EDGE_ZOOMS)
@pytest.mark.parametrize(
    "crop", [Rect(0, 0, 157, 151), Rect(31, 23, 101, 97)], ids=["whole", "cropped"]
)
def test_no_checkerboard_shows_at_the_edges_of_an_opaque_image(
    qapp: QApplication, qtbot: QtBot, zoom: float, crop: Rect
) -> None:
    """UX-NAV-09: the image ends on a whole screen pixel, with nothing behind it."""
    del qapp
    image = QImage(157, 151, QImage.Format.Format_RGB32)
    image.fill(FILL)
    window = _open(qtbot, image)
    window.session.document.restore(DocumentState(image, crop, ()))
    window.canvas.set_zoom(zoom)
    assert _stray_edge_pixels(window) == []


@pytest.mark.usefixtures("green_checker")
@pytest.mark.parametrize(
    "crop", [Rect(96, 0, 4, 100), Rect(0, 96, 100, 4)], ids=["right", "bottom"]
)
def test_a_sliver_cropped_from_the_far_edge_shows_the_image(
    qapp: QApplication, qtbot: QtBot, crop: Rect
) -> None:
    """A crop thinner than a screen pixel shows image, not the checkerboard."""
    del qapp
    image = QImage(100, 100, QImage.Format.Format_RGB32)
    image.fill(FILL)
    window = _open(qtbot, image)
    window.session.document.restore(DocumentState(image, crop, ()))
    window.canvas.set_zoom(0.1)
    assert _stray_edge_pixels(window) == []
    shot = window.canvas.viewport().grab().toImage()
    corner = window.canvas.origin() * shot.devicePixelRatio()
    assert shot.pixelColor(corner.toPoint()) == FILL  # Where clicks expect it


@pytest.mark.parametrize("start", [5, 15, 25])
def test_a_crop_between_half_pixels_keeps_its_width(
    qapp: QApplication, qtbot: QtBot, start: int
) -> None:
    """Ten image pixels at 10% take one screen pixel wherever the crop starts."""
    del qapp
    image = QImage(100, 100, QImage.Format.Format_RGB32)
    image.fill(FILL)
    window = _open(qtbot, image)
    if window.canvas.viewport().devicePixelRatioF() != 1.0:
        pytest.skip("the edges only fall on half pixels at 100% DPI")
    crop = Rect(start, 0, 10, 100)
    window.session.document.restore(DocumentState(image, crop, ()))
    window.canvas.set_zoom(0.1)
    shot = window.canvas.viewport().grab().toImage()
    row = round(window.canvas.rect_to_view(crop).center().y())
    shown = [shot.pixelColor(x, row) == FILL for x in range(shot.width())]
    assert sum(shown) == 1


@pytest.mark.parametrize("zoom", [3.3, 3.7, 4.0, 5.55])
@pytest.mark.parametrize(
    "crop", [Rect(0, 0, 95, 95), Rect(7, 9, 88, 86)], ids=["corner", "inside"]
)
def test_no_pixels_from_outside_the_crop_show(
    qapp: QApplication, qtbot: QtBot, zoom: float, crop: Rect
) -> None:
    """The crop ends between the same two image pixels on screen as in the image."""
    del qapp
    image = QImage(101, 101, QImage.Format.Format_RGB32)
    image.fill(QColor(0, 255, 0))
    painter = QPainter(image)
    painter.fillRect(QRectF(crop.x, crop.y, crop.width, crop.height), FILL)
    painter.end()
    window = _open(qtbot, image)
    window.session.document.restore(DocumentState(image, crop, ()))
    window.canvas.set_zoom(zoom)
    assert _stray_edge_pixels(window) == []


@pytest.mark.parametrize("zoom", [0.56, 1.25, 1.37, 2.5])
@pytest.mark.parametrize(
    "crop", [Rect(0, 0, 157, 151), Rect(31, 23, 126, 128)], ids=["whole", "offset"]
)
def test_annotations_stretch_with_the_snapped_image(
    qapp: QApplication, qtbot: QtBot, zoom: float, crop: Rect
) -> None:
    """A box drawn over the whole image ends on exactly the same screen pixels."""
    del qapp
    image = QImage(157, 151, QImage.Format.Format_RGB32)
    image.fill(QColor(0, 255, 0))
    style = Style(stroke=TRANSPARENT, fill=Color(255, 0, 255), width=1)
    cover = RectangleShape(rect=Rect(0, 0, 157, 151), style=style)
    window = _open(qtbot, image)
    window.session.document.restore(DocumentState(image, crop, (cover,)))
    window.canvas.set_zoom(zoom)
    assert _stray_edge_pixels(window) == []


@pytest.mark.usefixtures("green_checker")
def test_checkerboard_still_shows_through_transparent_pixels(
    qapp: QApplication, qtbot: QtBot
) -> None:
    """See-through parts of an image keep their checkerboard."""
    del qapp
    image = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    window = _open(qtbot, image)
    window.canvas.set_zoom(0.56)
    shot = window.canvas.viewport().grab().toImage()
    center = window.canvas.rect_to_view(window.session.document.crop).center()
    assert shot.pixelColor((center * shot.devicePixelRatio()).toPoint()) == CHECKER
