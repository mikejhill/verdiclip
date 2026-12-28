"""The shared look: legible colors, and roles the style sheet understands."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QLabel
from pytestqt.qtbot import QtBot

from verdiclip.design import DARK, LIGHT, Tokens, build_palette, build_sheet, set_role

THEMES = pytest.mark.parametrize("tokens", [LIGHT, DARK], ids=lambda t: t.name)


def luminance(color: str) -> float:
    """Return the WCAG relative luminance of ``color``."""
    parsed = QColor(color)
    channels: list[float] = [
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        for c in (parsed.redF(), parsed.greenF(), parsed.blueF())
    ]
    return float(0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2])


def contrast(one: str, other: str) -> float:
    """Return the WCAG contrast ratio of two colors."""
    light, dark = sorted((luminance(one), luminance(other)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


@THEMES
def test_text_meets_wcag_aa(tokens: Tokens) -> None:
    """UX-G-12: text, secondary text, links and errors reach 4.5:1."""
    for surface in (tokens.window, tokens.card, tokens.field):
        for ink in (tokens.text, tokens.muted, tokens.accent, tokens.error):
            assert contrast(ink, surface) >= 4.5, (ink, surface)
    for fill in (tokens.accent, tokens.accent_hover, tokens.accent_pressed):
        assert contrast(tokens.on_accent, fill) >= 4.5, fill


@THEMES
def test_control_edges_can_be_seen(tokens: Tokens) -> None:
    """UX-G-12: the edge that identifies a checkbox or field reaches 3:1."""
    for surface in (tokens.window, tokens.card, tokens.field):
        assert contrast(tokens.outline, surface) >= 3, surface


@THEMES
def test_palette_carries_the_accent(tokens: Tokens) -> None:
    """Painted widgets find the same colors in the palette as the sheet uses."""
    palette = build_palette(tokens)
    role = QPalette.ColorRole

    assert palette.color(role.Window) == QColor(tokens.window)
    assert palette.color(role.Highlight) == QColor(tokens.accent)
    assert palette.color(role.HighlightedText) == QColor(tokens.on_accent)
    disabled = palette.color(QPalette.ColorGroup.Disabled, role.WindowText)
    assert disabled == QColor(tokens.disabled)


@THEMES
def test_every_glyph_in_the_sheet_ships(tokens: Tokens) -> None:
    """A missing file would silently leave checked boxes without a tick."""
    files = re.findall(r'url\("([^"]+)"\)', build_sheet(tokens))

    assert len(files) >= 4
    for file in files:
        assert Path(file).is_file(), file
        assert tokens.name in Path(file).name


def test_role_restyles_a_shown_label(qtbot: QtBot) -> None:
    """A role set later still applies: Qt reads properties only when polishing."""
    label = QLabel("Folder not found")
    qtbot.addWidget(label)
    label.setStyleSheet('QLabel[role="error"] { color: #ff0000; }')
    label.show()

    set_role(label, "error")
    assert label.palette().color(QPalette.ColorRole.WindowText) == QColor("#ff0000")

    set_role(label, "")
    assert label.palette().color(QPalette.ColorRole.WindowText) != QColor("#ff0000")
