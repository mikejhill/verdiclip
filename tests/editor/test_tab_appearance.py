"""Rendered tab hierarchy follows user palette and keyboard focus."""

from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QImage, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyle
from pytestqt.qtbot import QtBot

from verdiclip.editor.chrome import ChromeStyle
from verdiclip.editor.tab_bar import DocumentTabBar

MARK_Y = 6  # Inside the accent along a current tab's top edge


def painted(bar: DocumentTabBar, area: QRect | None = None) -> QImage:
    """Return what ``bar`` shows, one pixel per logical pixel at any scale."""
    shown = bar.grab(area or bar.rect())
    image = shown.toImage().scaled(shown.deviceIndependentSize().toSize())
    image.setDevicePixelRatio(1)
    return image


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
    area = tab.adjusted(12, 10, 0, -2)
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


def test_current_tab_opens_onto_the_canvas(qtbot: QtBot) -> None:
    """UX-TAB-09: it is the canvas color down to the strip's last row."""
    bar = two_tabs(qtbot)
    image = painted(bar)
    current, other = bar.tabRect(0), bar.tabRect(1)
    backdrop = ChromeStyle(bar.palette()).backdrop
    assert image.pixel(current.center().x(), bar.height() - 1) == backdrop.rgb()
    assert image.pixel(other.center().x(), bar.height() - 1) != backdrop.rgb()


def test_accent_is_solid_and_the_first_tab_has_no_left_edge(qtbot: QtBot) -> None:
    """UX-TAB-09: both accent rows are full strength; the tools' line is the edge."""
    bar = two_tabs(qtbot)
    image = painted(bar)
    middle, accent = bar.tabRect(0).center().x(), bar.palette().highlight().color()
    assert [image.pixel(middle, y) for y in (5, 6)] == [accent.rgb()] * 2
    backdrop = ChromeStyle(bar.palette()).backdrop.rgb()
    assert image.pixel(0, bar.height() - 1) == backdrop
    assert image.pixel(bar.tabRect(0).right(), bar.height() - 1) != backdrop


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
    draw = QFontMetricsF.elidedText

    def elided(metrics: QFontMetricsF, *args: Any) -> str:  # noqa: ANN401  # Qt's own
        """Note what is painted."""
        shown.append(draw(metrics, *args))
        return shown[-1]

    bar = two_tabs(qtbot)
    monkeypatch.setattr(QFontMetricsF, "elidedText", elided)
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
    ("surface", "text", "base", "accent"),
    [
        ("#eeeeee", "#161616", "#ffffff", "#0055aa"),
        ("#202020", "#eeeeee", "#303030", "#66bbff"),
        ("#000000", "#ffffff", "#000000", "#ffff00"),
    ],
)
def test_active_marker_and_focus_survive_palette_changes(
    qtbot: QtBot,
    surface: str,
    text: str,
    base: str,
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
        (QPalette.ColorRole.Base, base),
        (QPalette.ColorRole.Text, text),
        (QPalette.ColorRole.Highlight, accent),
    ):
        palette.setColor(role, QColor(color))
    bar.setPalette(palette)
    bar.show()
    bar.activateWindow()
    qtbot.waitUntil(bar.isActiveWindow)
    bar.clearFocus()
    first = bar.tabRect(0)
    image = painted(bar)
    point = QPoint(first.center().x(), first.top() + MARK_Y)
    assert image.pixelColor(point) == QColor(accent)
    assert bar.tabRect(0).height() >= 30
    assert bar.elideMode() == Qt.TextElideMode.ElideMiddle
    bar.setCurrentIndex(1)
    second = bar.tabRect(1)
    assert painted(bar).pixelColor(
        QPoint(second.center().x(), second.top() + MARK_Y)
    ) == QColor(accent)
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
    assert bar.usesScrollButtons()
    assert not bar.grab().isNull()
    bar.setEnabled(False)
    assert not bar.grab().isNull()
