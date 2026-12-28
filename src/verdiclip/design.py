"""The look every VerdiClip window shares: colors, palette, and style sheet.

`docs/design/visual-design.md` explains the choices. Nothing else names a color
for a control; painted surfaces take theirs from the palette or from here.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QWidget

DIALOG_MARGIN: Final = 20
FIELD_HEIGHT: Final = 30
ASSETS: Final = Path(__file__).parent / "assets" / "ui"
CONTROL_RADIUS: Final = 6
CARD_RADIUS: Final = 10
# Painted over screenshots, whose colors are unknown, so the same in both themes
MARK: Final = QColor(8, 143, 112)
CAPTURE_MARK: Final = QColor(44, 194, 149)
PANEL: Final = QColor(23, 27, 26, 235)
PANEL_TEXT: Final = QColor(255, 255, 255)
PANEL_MUTED: Final = QColor(180, 194, 188)


@dataclass(frozen=True, slots=True)
class Tokens:
    """The colors of one theme."""

    name: str
    window: str
    card: str
    field: str
    control: str
    control_hover: str
    control_pressed: str
    border: str
    outline: str  # Edges that identify a control: 3:1 against the window
    text: str
    muted: str
    disabled: str
    accent: str
    accent_hover: str
    accent_pressed: str
    on_accent: str
    error: str


LIGHT: Final = Tokens(
    name="light",
    window="#F7F9F8",
    card="#FFFFFF",
    field="#FFFFFF",
    control="#FFFFFF",
    control_hover="#EFF3F1",
    control_pressed="#E4EAE7",
    border="#DBE2DF",
    outline="#7F8B87",
    text="#17201D",
    muted="#5A6662",
    disabled="#9AA5A1",
    accent="#087F64",
    accent_hover="#0A7059",
    accent_pressed="#075C49",
    on_accent="#FFFFFF",
    error="#B3261E",
)
DARK: Final = Tokens(
    name="dark",
    window="#1B1F1E",
    card="#232827",
    field="#171B1A",
    control="#2B3130",
    control_hover="#343B39",
    control_pressed="#3D4543",
    border="#353D3A",
    outline="#7D8985",
    text="#E9EEEC",
    muted="#9CA8A3",
    disabled="#66716D",
    accent="#3CCB9F",
    accent_hover="#56D6AF",
    accent_pressed="#2FB48B",
    on_accent="#06251C",
    error="#FF8A80",
)


def build_palette(tokens: Tokens) -> QPalette:
    """Return the application palette for ``tokens``."""
    role = QPalette.ColorRole
    palette = QPalette()
    colors = {
        role.Window: tokens.window,
        role.WindowText: tokens.text,
        role.Base: tokens.field,
        role.AlternateBase: tokens.card,
        role.Text: tokens.text,
        role.Button: tokens.control,
        role.ButtonText: tokens.text,
        role.BrightText: tokens.on_accent,
        role.ToolTipBase: tokens.card,
        role.ToolTipText: tokens.text,
        role.PlaceholderText: tokens.muted,
        role.Highlight: tokens.accent,
        role.HighlightedText: tokens.on_accent,
        role.Accent: tokens.accent,
        role.Link: tokens.accent,
        role.LinkVisited: tokens.accent,
        role.Light: tokens.card,
        role.Midlight: tokens.control_hover,
        role.Mid: tokens.border,
        role.Dark: tokens.outline,
        role.Shadow: "#000000",
    }
    for color_role, color in colors.items():
        palette.setColor(color_role, QColor(color))
    for color_role in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(
            QPalette.ColorGroup.Disabled, color_role, QColor(tokens.disabled)
        )
    palette.setColor(
        QPalette.ColorGroup.Disabled, role.Highlight, QColor(tokens.control_pressed)
    )
    return palette


def set_role(widget: QWidget, role: str) -> None:
    """Give ``widget`` a role the style sheet knows: title, muted, error, or ""."""
    if widget.property("role") == role:
        return
    widget.setProperty("role", role)
    # Qt matches properties only when it polishes a widget
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def build_sheet(tokens: Tokens) -> str:
    """Return the application style sheet for ``tokens``.

    Text fields are styled only inside dialogs: the editors that open on the
    canvas must keep their text exactly where the annotation draws it.
    """
    t = tokens

    def image(name: str) -> str:
        return f'url("{(ASSETS / f"{name}-{t.name}.svg").as_posix()}")'

    fields = "QDialog QLineEdit, QAbstractSpinBox, QComboBox"
    return f"""
QLabel[role="title"] {{ font-size: 20px; font-weight: 600; }}
QLabel[role="muted"] {{ color: {t.muted}; }}
QLabel[role="error"] {{ color: {t.error}; }}

QPushButton {{ background: {t.control}; color: {t.text};
  border: 1px solid {t.border}; border-radius: {CONTROL_RADIUS}px;
  padding: 5px 16px; min-height: 20px; }}
QPushButton:hover {{ background: {t.control_hover}; }}
QPushButton:pressed {{ background: {t.control_pressed}; }}
QPushButton:focus {{ border-color: {t.accent}; }}
QPushButton:checked {{ border-color: {t.accent}; color: {t.accent}; }}
QPushButton:default {{ background: {t.accent}; color: {t.on_accent};
  border-color: {t.accent}; font-weight: 600; }}
QPushButton:default:hover {{ background: {t.accent_hover}; }}
QPushButton:default:pressed {{ background: {t.accent_pressed}; }}
QPushButton:default:focus {{ border-color: {t.text}; }}
QPushButton:disabled {{ background: {t.control_hover}; color: {t.disabled};
  border-color: {t.border}; }}

{fields} {{ background: {t.field}; color: {t.text};
  border: 1px solid {t.border}; border-bottom-color: {t.outline};
  border-radius: {CONTROL_RADIUS}px; padding: 3px 8px; min-height: 22px;
  selection-background-color: {t.accent}; selection-color: {t.on_accent}; }}
QDialog QLineEdit:hover, QAbstractSpinBox:hover, QComboBox:hover {{
  border-color: {t.outline}; }}
QDialog QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus, QComboBox:on {{
  border-color: {t.accent}; }}
QDialog QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled {{
  color: {t.disabled}; background: {t.control_hover}; border-color: {t.border}; }}
QAbstractSpinBox QLineEdit, QComboBox QLineEdit {{ border: none; padding: 0;
  background: transparent; min-height: 0; }}
QAbstractSpinBox {{ padding-right: 24px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
  subcontrol-origin: border; width: 22px; border: none; margin-right: 1px; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{
  background: {t.control_pressed}; border-radius: 4px; }}
QAbstractSpinBox::up-arrow {{ image: {image("chevron-up")}; width: 12px;
  height: 12px; }}
QAbstractSpinBox::down-arrow {{ image: {image("chevron-down")}; width: 12px;
  height: 12px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{
  image: {image("chevron-up-disabled")}; }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{
  image: {image("chevron-down-disabled")}; }}
QComboBox {{ combobox-popup: 0; padding-right: 24px; }}
QComboBox::drop-down {{ subcontrol-origin: border;
  subcontrol-position: center right; width: 26px; border: none; }}
QComboBox::down-arrow {{ image: {image("chevron-down")}; width: 14px;
  height: 14px; }}
QComboBox::down-arrow:disabled {{ image: {image("chevron-down-disabled")}; }}
QComboBox QAbstractItemView {{ background: {t.card}; color: {t.text};
  border: 1px solid {t.border}; padding: 4px; outline: none;
  selection-background-color: {t.accent}; selection-color: {t.on_accent}; }}
QComboBox QAbstractItemView::item {{ min-height: 28px; padding: 0 6px; }}

QCheckBox, QRadioButton {{ spacing: 9px; min-height: 24px; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {t.disabled}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px;
  border: 1px solid {t.outline}; background: {t.field}; }}
QCheckBox::indicator {{ border-radius: 5px; }}
QRadioButton::indicator {{ border-radius: 9px; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover,
QCheckBox::indicator:focus, QRadioButton::indicator:focus {{
  border-color: {t.accent}; background: {t.control_hover}; }}
QCheckBox::indicator:checked {{ background: {t.accent}; border-color: {t.accent};
  image: {image("check")}; }}
QCheckBox::indicator:checked:focus {{ border-color: {t.text}; }}
QRadioButton::indicator:checked {{ width: 8px; height: 8px;
  border: 5px solid {t.accent}; background: {t.on_accent}; }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
  border-color: {t.border}; background: {t.control_hover}; }}
QCheckBox::indicator:checked:disabled {{ background: {t.disabled};
  border-color: {t.disabled}; }}

QDialog QToolButton {{ background: {t.control}; border: 1px solid {t.border};
  border-radius: {CONTROL_RADIUS}px; padding: 5px; }}
QDialog QToolButton:hover {{ background: {t.control_hover}; }}
QDialog QToolButton:focus {{ border-color: {t.accent}; }}
QDialog QToolButton::menu-indicator {{ image: none; }}

QGroupBox {{ background: {t.card}; border: 1px solid {t.border};
  border-radius: {CARD_RADIUS}px; margin-top: 24px; padding: 4px 6px; }}
QGroupBox[title=""] {{ margin-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left;
  left: 0; padding: 2px 0; color: {t.muted}; }}

QMenuBar {{ background: {t.window}; }}
QMenuBar::item {{ padding: 5px 10px; margin: 9px 0 9px 2px; border-radius: 5px;
  background: transparent; }}
QMenuBar::item:selected {{ background: {t.control_hover}; }}
QMenuBar::item:pressed {{ background: {t.control_pressed}; }}
QMenu {{ background: {t.card}; color: {t.text}; border: 1px solid {t.border};
  padding: 5px; }}
QMenu::item {{ padding: 7px 26px 7px 12px; border-radius: 5px; }}
QMenu::item:selected {{ background: {t.control_pressed}; color: {t.text}; }}
QMenu::item:disabled {{ color: {t.disabled}; background: transparent; }}
QMenu::icon {{ padding-left: 10px; }}
QMenu::separator {{ height: 1px; background: {t.border}; margin: 5px 8px; }}

QStatusBar {{ background: {t.window}; color: {t.muted};
  border-top: 1px solid {t.border}; }}
QStatusBar::item {{ border: none; }}
QLabel#subject {{ font-weight: 600; }}
QLabel#note, QStatusBar QLabel {{ color: {t.muted}; padding: 0 6px; }}
QToolTip {{ background: {t.card}; color: {t.text};
  border: 1px solid {t.border}; padding: 5px 7px; }}
QTabBar::close-button {{ image: {image("close")}; border-radius: 4px; }}
QTabBar::close-button:hover {{ background: {t.control_pressed}; }}

QScrollBar:vertical {{ width: 12px; background: transparent; margin: 0; }}
QScrollBar:horizontal {{ height: 12px; background: transparent; margin: 0; }}
QScrollBar::handle {{ background: {t.outline}; border-radius: 3px; margin: 3px; }}
QScrollBar::handle:hover {{ background: {t.muted}; }}
QScrollBar::handle:vertical {{ min-height: 32px; }}
QScrollBar::handle:horizontal {{ min-width: 32px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
"""
