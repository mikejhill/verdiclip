"""Tests for the style bar."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest
from PySide6.QtGui import QAction, QColor, QFont
from PySide6.QtWidgets import QLabel
from pytestqt.qtbot import QtBot

from verdiclip.document.rich_text import TextAttr, TextFormat
from verdiclip.document.style import TRANSPARENT, Color, HAlign, Style, VAlign
from verdiclip.editor.session import ToolId
from verdiclip.editor.style_bar import (
    FIELD_LAYOUT,
    PALETTE,
    PALETTE_NAMES,
    ColorButton,
    StyleBar,
    TextFit,
)

# Each control's edit, applied to a default style


def _changes(bar: StyleBar) -> list[Callable[[Style], Style]]:
    changes: list[Callable[[Style], Style]] = []
    bar.style_changed.connect(changes.append)
    return changes


def _menu_texts(button: ColorButton) -> list[str]:
    menu = button.menu()
    assert menu is not None
    menu.aboutToShow.emit()  # As it does before it lists the colors
    return [a.text() for a in menu.actions() if not a.isSeparator()]


def _menu_action(button: ColorButton, text: str) -> QAction:
    menu = button.menu()
    assert menu is not None
    menu.aboutToShow.emit()
    return next(a for a in menu.actions() if a.text() == text)


@pytest.mark.parametrize(
    ("name", "field"),
    [("_stroke", "stroke"), ("_fill", "fill"), ("_outline", "outline")],
)
def test_color_choices_change_their_own_field(
    qtbot: QtBot, name: str, field: str
) -> None:
    """Picking a palette color changes only that color of the style."""
    bar = StyleBar()
    qtbot.addWidget(bar)
    changes = _changes(bar)
    button = getattr(bar, name)
    assert isinstance(button, ColorButton)

    _menu_action(button, PALETTE_NAMES[4]).trigger()

    assert len(changes) == 1
    assert changes[0](Style()) == replace(Style(), **{field: PALETTE[4]})
    assert button.color == PALETTE[4]


def test_number_and_font_edits(qtbot: QtBot) -> None:
    """Width, font, size, and shadow each change only their field."""
    bar = StyleBar()
    qtbot.addWidget(bar)
    changes = _changes(bar)
    toggled: list[tuple[TextAttr, bool]] = []
    bar.format_toggled.connect(lambda attr, on: toggled.append((attr, on)))
    base = Style()

    bar._width.setValue(9)
    bar._font_size.setValue(31)
    bar._font.setCurrentFont(QFont("Courier New"))
    bar._bold.setChecked(True)
    bar._italic.setChecked(True)
    bar._underline.setChecked(True)
    bar._shadow.setChecked(True)

    applied = [change(base) for change in changes]
    family = bar._font.currentFont().family()
    assert replace(base, width=9.0) in applied
    assert replace(base, font_size=31) in applied
    assert replace(base, font_family=family) in applied
    assert replace(base, shadow=True) in applied
    assert len(applied) == 4
    assert toggled == [
        (TextAttr.BOLD, True),
        (TextAttr.ITALIC, True),
        (TextAttr.UNDERLINE, True),
    ]


def test_alignment_buttons_are_exclusive_and_emit(qtbot: QtBot) -> None:
    """Alignment is one choice per axis, each emitting its value."""
    bar = StyleBar()
    qtbot.addWidget(bar)
    changes = _changes(bar)

    bar._h_align[HAlign.RIGHT].trigger()
    bar._v_align[VAlign.BOTTOM].trigger()

    assert [c(Style()) for c in changes] == [
        replace(Style(), h_align=HAlign.RIGHT),
        replace(Style(), v_align=VAlign.BOTTOM),
    ]
    assert bar._h_align[HAlign.RIGHT].isChecked()
    assert not bar._h_align[HAlign.LEFT].isChecked()
    assert all(a.isCheckable() for a in bar._v_align.values())


def test_populating_emits_nothing(qtbot: QtBot) -> None:
    """Showing a style never echoes it back as an edit."""
    bar = StyleBar()
    qtbot.addWidget(bar)
    changes = _changes(bar)
    fits: list[bool] = []
    bar.auto_fit_toggled.connect(fits.append)

    style = Style(
        stroke=PALETTE[2],
        fill=PALETTE[3],
        outline=PALETTE[5],
        width=7,
        font_size=22,
        bold=True,
        italic=True,
        shadow=True,
        h_align=HAlign.CENTER,
        v_align=VAlign.MIDDLE,
    )
    bar.show_for(FIELD_LAYOUT[ToolId.TEXT], style, TextFit.FIXED)

    assert changes == []
    assert fits == []
    assert bar._stroke.color == PALETTE[2]
    assert bar._fill.color == PALETTE[3]
    assert bar._outline.color == PALETTE[5]
    assert bar._width.value() == 7
    assert bar._font_size.value() == 22
    assert bar._bold.isChecked()
    assert bar._italic.isChecked()
    assert bar._shadow.isChecked()
    assert bar._h_align[HAlign.CENTER].isChecked()
    assert bar._v_align[VAlign.MIDDLE].isChecked()
    # Edits after populating are reported again
    toggled: list[tuple[TextAttr, bool]] = []
    bar.format_toggled.connect(lambda attr, on: toggled.append((attr, on)))
    bar.show_text_format(TextFormat(underline=True))
    assert toggled == []
    assert bar._underline.isChecked()
    assert not bar._bold.isChecked()
    bar._bold.setChecked(True)
    bar._width.setValue(3)
    assert toggled == [(TextAttr.BOLD, True)]
    assert len(changes) == 1


def test_fields_are_named_by_icons_and_tooltips(qtbot: QtBot) -> None:
    """UX-SEL-12: no field shows a text label, and each says what it sets."""
    bar = StyleBar()
    qtbot.addWidget(bar)

    bar.show_for(FIELD_LAYOUT[ToolId.TEXT], Style())
    assert bar._stroke.toolTip() == "Text color"
    assert bar._fill.accessibleName() == "Background color"
    assert bar._outline.toolTip() == "Outline color"
    assert bar._width.toolTip() == "Outline width in pixels"
    line = bar._width_glyph.pixmap().toImage()

    bar.show_for(FIELD_LAYOUT[ToolId.OBFUSCATE], Style())
    assert bar._width.accessibleName() == "Pixel size"
    assert bar._width_glyph.pixmap().toImage() != line
    assert not any(label.text() for label in bar.findChildren(QLabel))


def test_very_large_sizes_are_shown_as_they_are(qtbot: QtBot) -> None:
    """A counter dragged beyond the usual range still shows its real size."""
    bar = StyleBar()
    qtbot.addWidget(bar)
    labels = FIELD_LAYOUT[ToolId.COUNTER]

    bar.show_for(labels, Style(font_size=1200))
    assert bar._font_size.value() == 1200
    bar.show_for(labels, Style(font_size=20))
    assert bar._font_size.value() == 20


def test_color_icon_shows_the_glyph_and_the_color(qtbot: QtBot) -> None:
    """The bar under a glyph is the color, or struck through for none."""
    bar = StyleBar()
    qtbot.addWidget(bar)

    def under_glyph(color: Color) -> QColor:
        bar.show_for(FIELD_LAYOUT[ToolId.TEXT], Style(fill=color))
        image = bar._fill.icon().pixmap(48, 48).toImage()
        scale = image.width() / 48
        return image.pixelColor(round(10 * scale), round(41 * scale))

    assert under_glyph(Color(0, 0, 255)) == QColor(0, 0, 255)
    assert under_glyph(TRANSPARENT).alpha() == 0


def test_font_family_is_shown(qtbot: QtBot) -> None:
    """The font box shows the style's family."""
    bar = StyleBar()
    qtbot.addWidget(bar)
    shown = bar._font.currentFont().family()
    # Aliases such as "Serif" resolve to a real family, so pick one that
    # names itself and differs from what the box shows already.
    family = next(
        name
        for name in (bar._font.itemText(i) for i in range(bar._font.count()))
        if name != shown and QFont(name).family() == name
    )

    bar.show_for(FIELD_LAYOUT[ToolId.TEXT], Style(font_family=family))

    assert bar._font.currentFont().family() == family


def test_controls_explain_themselves(qtbot: QtBot) -> None:
    """Each control has a tooltip and B / I look bold and italic."""
    bar = StyleBar()
    qtbot.addWidget(bar)

    bar.show_for(FIELD_LAYOUT[ToolId.RECTANGLE], Style())
    assert bar._stroke.toolTip() == "Line and text color"
    assert bar._fill.toolTip() == "Fill color"
    assert bar._width.toolTip() == "Line width in pixels"
    assert bar._font_size.toolTip() == "Font size"
    assert bar._bold.toolTip() == "Bold (Ctrl+B)"
    assert bar._italic.toolTip() == "Italic (Ctrl+I)"
    assert bar._underline.toolTip() == "Underline (Ctrl+U)"
    assert bar._underline.font().underline()
    assert bar._underline.isCheckable()
    assert bar._bold.font().bold()
    assert not bar._bold.font().italic()
    assert bar._italic.font().italic()
    assert not bar._italic.font().bold()
    assert bar._bold.isCheckable()
    assert bar._italic.isCheckable()
    assert bar._shadow.toolTip() == "Drop shadow"
    assert bar._auto_fit.toolTip() == "Size the box to its text"


class TestColorButton:
    """The swatch button's palette menu."""

    def test_menu_with_none(self, qtbot: QtBot) -> None:
        """None first, then the palette, then More colors…."""
        button = ColorButton(allow_none=True)
        qtbot.addWidget(button)
        assert _menu_texts(button) == [
            "None",
            *PALETTE_NAMES,
            "More colors…",
        ]
        menu = button.menu()
        assert menu is not None
        assert all(not a.icon().isNull() for a in menu.actions()[: len(PALETTE) + 1])

    def test_menu_without_none(self, qtbot: QtBot) -> None:
        """A stroke can't be none."""
        button = ColorButton(allow_none=False)
        qtbot.addWidget(button)
        assert _menu_texts(button)[0] == PALETTE_NAMES[0]
        assert "None" not in _menu_texts(button)

    def test_none_chooses_transparent(self, qtbot: QtBot) -> None:
        """Choosing None emits and shows transparent."""
        button = ColorButton(allow_none=True)
        qtbot.addWidget(button)
        button.set_color(PALETTE[0])
        chosen: list[Color] = []
        button.color_chosen.connect(chosen.append)

        _menu_action(button, "None").trigger()

        assert chosen == [TRANSPARENT]
        assert button.color == TRANSPARENT

    def test_swatches_differ_by_color(self, qtbot: QtBot) -> None:
        """A swatch is drawn in its color; none gets a slash on white."""
        del qtbot
        red = ColorButton.swatch(PALETTE[0]).pixmap(36, 36).toImage()
        none = ColorButton.swatch(TRANSPARENT).pixmap(36, 36).toImage()

        assert red.pixelColor(18, 18) == QColor(PALETTE[0].hex)
        assert none.pixelColor(10, 10) == QColor("white")
        assert none.pixelColor(18, 18) == QColor(220, 0, 0)
        assert red.pixelColor(0, 0).alpha() == 0  # Transparent margin
        assert red.pixelColor(18, 2) == QColor(128, 136, 133)  # Gray border
