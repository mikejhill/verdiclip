"""Tests for theme-aware editor chrome."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QColor

from verdiclip.design import DARK, LIGHT, Tokens, build_palette
from verdiclip.editor.chrome import ChromeStyle


def chrome(tokens: Tokens) -> ChromeStyle:
    """Return the chrome of a window in one theme."""
    return ChromeStyle(build_palette(tokens))


class TestChromeStyle:
    """Tests for ChromeStyle."""

    def test_backdrop_recedes_behind_the_window(self) -> None:
        """UX-G-08: the canvas is a step darker than the bars in either theme."""
        for tokens in (LIGHT, DARK):
            style = chrome(tokens)
            assert style.backdrop.lightness() < QColor(tokens.window).lightness()
        assert chrome(LIGHT).backdrop.lightness() > 180
        assert chrome(DARK).backdrop.lightness() < 40

    def test_dark_means_lightness_below_the_midpoint(self) -> None:
        """Lightness 127 counts as dark and 128 as light."""
        palette = build_palette(LIGHT)
        palette.setColor(palette.ColorRole.Window, QColor.fromHsl(0, 0, 127))
        assert ChromeStyle(palette).is_dark
        palette.setColor(palette.ColorRole.Window, QColor.fromHsl(0, 0, 128))
        assert not ChromeStyle(palette).is_dark

    @pytest.mark.parametrize(("tokens", "tint"), [(LIGHT, 0.14), (DARK, 0.22)])
    def test_checked_tool_is_tinted_with_the_accent(
        self, tokens: Tokens, tint: float
    ) -> None:
        """The selected tool gets a soft tint of the palette's accent."""
        accent = QColor(tokens.accent)
        red, green, blue = accent.red(), accent.green(), accent.blue()

        sheet = chrome(tokens).toolbar_sheet(26)

        assert (
            f"QToolButton:checked {{ background: rgba({red}, {green}, {blue}, {tint});"
            in sheet
        )
        assert "min-width: 26px; min-height: 26px;" in sheet

    def test_primary_action_is_filled(self) -> None:
        """The one primary action stands out, with ink made for the accent."""
        style = chrome(DARK)

        assert style.accent == QColor(DARK.accent)
        assert style.on_accent == QColor(DARK.on_accent)
        assert (
            f"QToolButton#primaryAction {{ background: {DARK.accent.lower()};"
            f" color: {DARK.on_accent.lower()};"
        ) in style.toolbar_sheet()

    def test_hover_and_press_tint_the_text_color(self) -> None:
        """Hover and press follow the palette, so contrast themes work too."""
        text = QColor(LIGHT.text)
        ink = f"rgba({text.red()}, {text.green()}, {text.blue()}"

        sheet = chrome(LIGHT).toolbar_sheet()

        assert f"QToolButton:hover {{ background: {ink}, 0.08); }}" in sheet
        assert f"QToolButton:pressed {{ background: {ink}, 0.14); }}" in sheet

    def test_only_touch_windows_enlarge_fields(self) -> None:
        """UX-TCH-14: fields grow to the target, counting their frame."""
        assert "min-height: 18px;" in ChromeStyle.field_sheet(0)
        assert "min-width" not in ChromeStyle.field_sheet(0)
        assert "min-height: 36px; min-width: 44px;" in ChromeStyle.field_sheet(44)
        assert "min-height: 44px; min-width: 44px;" in chrome(LIGHT).status_sheet(44)
        assert "min-height: 18px; min-width: 0px;" in chrome(LIGHT).status_sheet()
