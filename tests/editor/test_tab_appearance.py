"""Rendered tab hierarchy follows user palette and keyboard focus."""

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyle
from pytestqt.qtbot import QtBot

from verdiclip.editor.tab_bar import DocumentTabBar

EDGE_Y = 4  # The top edge of a tab's box


def painted(bar: DocumentTabBar, area: QRect | None = None) -> QImage:
    """Return what ``bar`` shows, one pixel per logical pixel at any scale."""
    shown = bar.grab(area or bar.rect())
    image = shown.toImage().scaled(shown.deviceIndependentSize().toSize())
    image.setDevicePixelRatio(1)
    return image


def distance(a: QColor, b: QColor) -> int:
    """Return how different two colors are."""
    return (
        abs(a.red() - b.red()) + abs(a.green() - b.green()) + abs(a.blue() - b.blue())
    )


def outline_is_solid(bar: DocumentTabBar, index: int) -> bool:
    """Return whether a tab's outline is the accent itself, not a blend of it."""
    tab = bar.tabRect(index)
    shown = painted(bar).pixelColor(tab.center().x(), tab.top() + EDGE_Y)
    assert shown != bar.palette().window().color(), "the tab has no outline"
    return shown == bar.palette().highlight().color()


def ink_contrast(bar: DocumentTabBar, index: int) -> int:
    """Return how far the strongest pixel of a tab's name is from its fill."""
    image = painted(bar, bar.tabRect(index).adjusted(12, 10, -30, -4))
    fill = image.pixelColor(0, 0).lightness()
    return max(
        abs(image.pixelColor(x, y).lightness() - fill)
        for x in range(image.width())
        for y in range(image.height())
    )


def capitals_center(bar: DocumentTabBar, tab: QRect) -> float:
    """Return the middle row of a name's painted "H"."""
    bar.setTabText(bar.tabAt(tab.center()), "HHHH")
    tab = bar.tabRect(bar.tabAt(tab.topLeft() + QPoint(5, 5)))
    area = tab.adjusted(12, 8, 0, -6)
    area.setWidth(12)
    image = painted(bar, area)
    fill = image.pixelColor(0, 0).lightness()
    rows = [
        y
        for y in range(image.height())
        if any(
            abs(image.pixelColor(x, y).lightness() - fill) > 60
            for x in range(image.width())
        )
    ]
    return area.top() + (rows[0] + rows[-1]) / 2


def two_tabs(qtbot: QtBot) -> DocumentTabBar:
    """Return a shown strip whose first tab is current."""
    bar = DocumentTabBar(36)
    qtbot.addWidget(bar)
    bar.addTab("2026-12-31_12-24-47_Screenshot.png")
    bar.addTab("logo.png")
    bar.resize(600, bar.sizeHint().height())
    bar.show()
    return bar


def test_current_tab_is_a_box_apart_from_the_canvas(qtbot: QtBot) -> None:
    """UX-TAB-09: tinted like the active tool, with the strip showing around it."""
    bar = two_tabs(qtbot)
    image = painted(bar)
    window = bar.palette().window().color().rgb()
    tab = bar.tabRect(0)
    middle, bottom = tab.center().x(), bar.height() - 1
    assert [image.pixel(middle, y) for y in (0, 3, bottom - 3, bottom)] == [window] * 4
    assert [image.pixel(x, tab.center().y()) for x in (0, 2)] == [window] * 2
    edge, fill = image.pixelColor(middle, 4), image.pixelColor(middle, 6)
    assert window not in {edge.rgb(), fill.rgb()}
    accent = bar.palette().highlight().color()
    assert distance(edge, accent) < distance(fill, accent)
    assert image.pixel(bar.tabRect(1).left() + 8, 8) == window


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 2.0])
def test_lines_part_inactive_tabs(qtbot: QtBot, scale: float) -> None:
    """UX-TAB-09: a sharp line between two of them, and none beside the current."""
    bar = two_tabs(qtbot)
    for name in ("Trail map.png", "Recipe.png"):
        bar.addTab(name)
    bar.resize(900, bar.height())

    def lined() -> list[bool]:
        """Return whether a line stands before each tab but the first."""
        image = QImage(bar.size() * scale, QImage.Format.Format_RGB32)
        image.setDevicePixelRatio(scale)
        bar.render(image)
        window = bar.palette().window().color().rgb()
        found = []
        for index in range(1, 4):
            left = round(bar.tabRect(index).left() * scale)
            level = image.height() // 2
            near = [image.pixel(left + x, level) for x in range(-2, 3)]
            drawn = [pixel for pixel in near if pixel != window]
            assert len(set(drawn)) <= 1, "the line is blurred"
            assert len(drawn) <= int(scale), "the line is too thick"
            found.append(bool(drawn))
        return found

    assert lined() == [False, True, True]
    bar.setCurrentIndex(2)
    assert lined() == [True, False, False]


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 1.75, 2.0])
def test_outline_is_sharp_at_any_scale(qtbot: QtBot, scale: float) -> None:
    """UX-TAB-09: each side fills whole pixels, so none is blurred."""
    bar = two_tabs(qtbot)
    palette = QPalette(bar.palette())
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#5a6662"))
    bar.setPalette(palette)  # Not a contrast theme, so the line is see-through
    image = QImage(bar.size() * scale, QImage.Format.Format_RGB32)
    image.setDevicePixelRatio(scale)
    bar.render(image)
    tab = bar.tabRect(0)
    middle, level = round(tab.center().x() * scale), round(8 * scale)
    height, width = image.height(), round((tab.right() + 1) * scale)
    down = [image.pixel(middle, y) for y in range(height // 4)]
    up = [image.pixel(middle, height - 1 - y) for y in range(height // 4)]
    middle_y = height // 2
    across = [image.pixel(x, middle_y) for x in range(level)]
    back = [image.pixel(width - 1 - x, middle_y) for x in range(level)]
    for side in (down, up, across, back):
        # The strip, the outline, the fill, and nothing in between but rounding
        kinds: list[QColor] = []
        for color in map(QColor, side):
            if all(distance(color, kind) > 9 for kind in kinds):
                kinds.append(color)
        assert len(kinds) == 3
        assert side.count(side[0]) >= 2


def test_tab_is_no_wider_than_its_name_needs(qtbot: QtBot) -> None:
    """UX-TAB-09: the room beside a name is the same however long it is."""
    bar = two_tabs(qtbot)
    metrics = bar.fontMetrics()
    names = ("Weekend photo", "Weekend photo collection")
    for index, name in enumerate(names):
        bar.setTabText(index, name)
    spare = [
        bar.tabRect(index).width() - metrics.horizontalAdvance(name)
        for index, name in enumerate(names)
    ]
    assert abs(spare[0] - spare[1]) <= 1  # Names are rounded to whole pixels
    assert max(spare) <= 48


def test_pointed_at_tab_is_washed(qtbot: QtBot) -> None:
    """UX-TAB-09: a tab that is not current answers the pointer."""
    bar = two_tabs(qtbot)
    corner = bar.tabRect(1).topLeft() + QPoint(10, 10)
    window = bar.palette().window().color().rgb()
    QTest.mouseMove(bar, bar.tabRect(0).center())
    assert painted(bar).pixel(corner) == window
    QTest.mouseMove(bar, bar.tabRect(1).center())
    assert painted(bar).pixel(corner) != window


def test_names_that_fit_are_shown_whole(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UX-TAB-09: at any scale, only a name past the width limit is elided."""
    shown: list[str] = []
    fit = DocumentTabBar.shown_name

    def fitted(bar: DocumentTabBar, index: int, room: float) -> str:
        """Note what is painted."""
        shown.append(fit(bar, index, room))
        return shown[-1]

    bar = two_tabs(qtbot)
    monkeypatch.setattr(DocumentTabBar, "shown_name", fitted)
    for size in (8.3, 9.0, 11.7, 13.1):
        font = bar.font()
        font.setPointSizeF(size)
        bar.setFont(font)
        for name in ("Invoice draft.png", "logo-final (2).png", "Weekend photo.png"):
            bar.setTabText(0, name)
            shown.clear()
            painted(bar)
            assert name in shown


def test_close_button_is_level_with_the_name(qtbot: QtBot) -> None:
    """UX-TAB-09: it keeps one place, whichever tab is current."""
    bar = two_tabs(qtbot)
    for current in (0, 1):
        bar.setCurrentIndex(current)
        bar.grab()
        for index in (0, 1):
            button = bar.tabButton(index, DocumentTabBar.ButtonPosition.RightSide)
            tab = bar.tabRect(index)
            assert tab.right() + 1 - button.geometry().right() - 1 == 8
            assert abs(button.geometry().center().y() - capitals_center(bar, tab)) <= 1


@pytest.mark.parametrize(("alpha", "muted"), [(255, True), (128, False)])
def test_other_names_are_muted_except_in_a_contrast_theme(
    qtbot: QtBot,
    alpha: int,
    muted: bool,  # noqa: FBT001  # Parametrized
) -> None:
    """UX-TAB-09: Qt fades the text where a palette has no muted color."""
    bar = two_tabs(qtbot)
    palette = QPalette(bar.palette())
    palette.setColor(QPalette.ColorRole.Window, QColor("#000000"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(120, 120, 120, alpha))
    bar.setPalette(palette)
    QTest.mouseMove(bar, bar.tabRect(0).center())
    assert (ink_contrast(bar, 1) < 130) is muted
    assert ink_contrast(bar, 0) > 130


@pytest.mark.parametrize(
    ("surface", "text", "muted", "accent"),
    [
        ("#eeeeee", "#161616", "#5a6662", "#0055aa"),
        ("#202020", "#eeeeee", "#9ca8a3", "#66bbff"),
        ("#000000", "#ffffff", "#80ffffff", "#ffff00"),  # As in a contrast theme
    ],
)
def test_active_marker_and_focus_survive_palette_changes(
    qtbot: QtBot,
    surface: str,
    text: str,
    muted: str,
    accent: str,
) -> None:
    """Light, dark and high-contrast palettes retain a visible selected marker."""
    bar = DocumentTabBar()
    qtbot.addWidget(bar)
    bar.addTab("Invoice capture with an editable title")
    bar.addTab("Second capture")
    bar.resize(600, 60)
    palette = QPalette(bar.palette())
    for role, color in (
        (QPalette.ColorRole.Window, surface),
        (QPalette.ColorRole.WindowText, text),
        (QPalette.ColorRole.PlaceholderText, muted),
        (QPalette.ColorRole.Text, text),
        (QPalette.ColorRole.Highlight, accent),
    ):
        palette.setColor(role, QColor(color))
    bar.setPalette(palette)
    bar.show()
    bar.activateWindow()
    qtbot.waitUntil(bar.isActiveWindow)
    bar.clearFocus()
    assert outline_is_solid(bar, 0) is (QColor(muted).alpha() < 255)
    assert bar.tabRect(0).height() >= 30
    assert bar.elideMode() == Qt.TextElideMode.ElideMiddle
    bar.setCurrentIndex(1)
    assert outline_is_solid(bar, 1) is (QColor(muted).alpha() < 255)
    bar.setFocus()
    assert bar.hasFocus()
    focused = painted(bar)
    bar.clearFocus()
    assert focused != painted(bar)
    assert bar.accessibleName() == "Capture tabs"
    side = bar.style().styleHint(QStyle.StyleHint.SH_TabBar_CloseButtonPosition)
    close = bar.tabButton(1, DocumentTabBar.ButtonPosition(side))
    assert close.isVisible()
    bar.setTabEnabled(0, False)  # noqa: FBT003  # Qt positional-only API
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#00ff00"))
    bar.setPalette(palette)
    before_disabled_tint = painted(bar, bar.tabRect(0))
    disabled = QColor("#ff007f")
    palette.setColor(
        QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled
    )
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled)
    bar.setPalette(palette)
    pixels = painted(bar, bar.tabRect(0))
    # Compare two controlled disabled brushes. Antialiasing and native close
    # glyphs can contain individual colored samples even before this change.
    # Green -> magenta must increase the integrated magenta/green opponent
    # channel; blank rendering or unchanged neutral text cannot satisfy this.
    # This verifies disabled-palette influence across the rendered header.
    before_chroma = sum(
        color.red() + color.blue() - 2 * color.green()
        for y in range(before_disabled_tint.height())
        for x in range(before_disabled_tint.width())
        for color in [before_disabled_tint.pixelColor(x, y)]
    )
    after_chroma = sum(
        color.red() + color.blue() - 2 * color.green()
        for y in range(pixels.height())
        for x in range(pixels.width())
        for color in [pixels.pixelColor(x, y)]
    )
    assert after_chroma > before_chroma, (before_chroma, after_chroma)
    bar.resize(180, 60)
    assert not bar.grab().isNull()
    bar.setEnabled(False)
    assert not bar.grab().isNull()
