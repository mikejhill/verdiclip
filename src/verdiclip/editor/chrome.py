"""Theme-aware colors and styling for the editor's toolbars and canvas."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from PySide6.QtGui import QColor, QPalette

BUTTON_SIZE: Final = 28
BAR_PADDING: Final = 3
# What the app style sheet adds above and below a field's text
_FIELD_FRAME: Final = 8
# Height of a field's text in the style bar, whose fields are lower than a dialog's
_COMPACT_FIELD: Final = 18
TOUCH_TARGET: Final = 44
LIGHTNESS_MIDPOINT: Final = 128


@dataclass(frozen=True, slots=True)
class ControlSizes:
    """How large a window's controls are; set when it opens (UX-T9)."""

    button: int  # In the tool palette
    action: int  # Beside the menus
    compact_button: int  # In the style bar
    icon: int
    tab: int
    target: int = 0  # Least height of everything else, 0 for the style's own


MOUSE_SIZES: Final = ControlSizes(
    button=BUTTON_SIZE, action=20, compact_button=18, icon=20, tab=36
)
# Buttons add 3 px of padding and border on each side
TOUCH_SIZES: Final = ControlSizes(
    button=TOUCH_TARGET - 6,
    action=TOUCH_TARGET - 6,
    compact_button=TOUCH_TARGET - 6,
    icon=22,
    tab=TOUCH_TARGET + 6,
    target=TOUCH_TARGET,
)
# Rows a finger can hit. Styled items lose the native highlight, so it is set.
TOUCH_MENU_SHEET: Final = (
    "QMenu::item { padding: 15px 28px; }"
    "QMenu::item:selected { background: palette(highlight);"
    " color: palette(highlighted-text); }"
)
TOUCH_MENU_BAR_SHEET: Final = (
    "QMenuBar::item { padding: 15px 12px; }"
    "QMenuBar::item:selected { background: palette(highlight);"
    " color: palette(highlighted-text); }" + TOUCH_MENU_SHEET
)


class ChromeStyle:
    """Derive toolbar and canvas colors from the active palette."""

    def __init__(self, palette: QPalette) -> None:
        self._window = palette.color(QPalette.ColorRole.Window)
        self._text = palette.color(QPalette.ColorRole.WindowText)
        # Highlight, not Accent: contrast themes define only the former
        self._accent = palette.color(QPalette.ColorRole.Highlight)
        self._on_accent = palette.color(QPalette.ColorRole.HighlightedText)
        self._border = palette.color(QPalette.ColorRole.Mid)
        self._outline = palette.color(QPalette.ColorRole.Dark)
        self._card = palette.color(QPalette.ColorRole.AlternateBase)

    @property
    def is_dark(self) -> bool:
        """True when the window background is dark."""
        return self._window.lightness() < LIGHTNESS_MIDPOINT

    @property
    def backdrop(self) -> QColor:
        """Return the canvas color around the image: a step off the window color."""
        if self.is_dark:
            return self._window.darker(145)
        return self._window.darker(107)

    @property
    def accent(self) -> QColor:
        """Return the color of what is chosen, for icon ink."""
        return self._accent

    @property
    def on_accent(self) -> QColor:
        """Return the color of ink on an accent fill."""
        return self._on_accent

    @property
    def chosen(self) -> QColor:
        """Return the soft accent tint behind what is chosen: a tool or a tab."""
        tint = QColor(self._accent)
        tint.setAlphaF(self._chosen_alpha)
        return tint

    @property
    def _chosen_alpha(self) -> float:
        return 0.22 if self.is_dark else 0.14

    @property
    def area_line(self) -> QColor:
        """Return the color of lines between areas: firmer than those in a bar."""
        faint, firm = self._border, self._outline
        return QColor(
            (faint.red() + firm.red()) // 2,
            (faint.green() + firm.green()) // 2,
            (faint.blue() + firm.blue()) // 2,
        )

    def top_row_sheet(self) -> str:
        """Return a sheet that sets the top row, and its parts, off by lines."""
        line = self.area_line.name()
        return (
            f"QWidget#topRow {{ border-bottom: 1px solid {line}; }}"
            f"QFrame#areaLine {{ background: {line}; border: none;"
            " margin: 6px 0; }"
        )

    def toolbar_sheet(self, button: int = BUTTON_SIZE) -> str:
        """Return a style sheet for tool and action buttons.

        The selected tool gets a soft accent tint under an accent-colored icon.
        The one primary action is filled. Give the sheet to a bar's overflow
        panel too: it is a child of the window, not of the bar.
        """
        hover = self._rgba(self._text, 0.08)
        pressed = self._rgba(self._text, 0.14)
        checked = self._rgba(self._accent, self._chosen_alpha)
        accent, ink = self._accent.name(), self._on_accent.name()
        accent_hover = self._accent.lighter(110)
        if not self.is_dark:
            accent_hover = self._accent.darker(110)
        hovered, line = accent_hover.name(), self._border.name()
        return (
            f"QToolBar {{ spacing: 3px; padding: {BAR_PADDING}px; border: none; }}"
            f"QToolBar::separator {{ background: {self._border.name()};"
            " width: 1px; height: 1px; margin: 6px; }"
            f"QToolButton {{ min-width: {button}px; min-height: {button}px;"
            " border: 1px solid transparent; border-radius: 6px; padding: 2px; }"
            f"QToolButton:hover {{ background: {hover}; }}"
            f"QToolButton:pressed {{ background: {pressed}; }}"
            f"QToolButton:focus {{ border-color: {accent}; }}"
            f"QToolButton:checked {{ background: {checked}; color: {accent}; }}"
            f'QToolButton[holdsChoice="true"] {{ background: {checked}; }}'
            "QToolButton:disabled { background: transparent; }"
            "QToolButton::menu-indicator { image: none; }"
            f"QToolButton#primaryAction {{ background: {accent}; color: {ink};"
            " font-weight: 600; padding: 2px 10px 2px 8px; }"
            f"QToolButton#primaryAction:hover {{ background: {hovered}; }}"
            f"QToolButton#primaryAction:focus {{ border-color: {self._text.name()}; }}"
            f"QToolButton#primaryAction:disabled {{ background: {hover};"
            f" color: {self._rgba(self._text, 0.4)}; }}"
            f"QFrame#divider {{ background: {line}; border: none;"
            " margin: 5px 4px; }"
            f"QFrame#rule {{ background: {line}; border: none;"
            " margin: 4px 5px; }"
            f"QFrame#overflow {{ background: {self._card.name()};"
            f" border: 1px solid {self._outline.name()}; border-radius: 8px; }}"
        )

    @staticmethod
    def field_sheet(target: int) -> str:
        """Return a sheet for a bar's fields: ``target`` high, or compact if 0."""
        if not target:
            return (
                "QAbstractSpinBox, QComboBox"
                f" {{ min-height: {_COMPACT_FIELD}px; padding-top: 2px;"
                " padding-bottom: 2px; }"
            )
        return (
            "QAbstractSpinBox, QComboBox"
            f" {{ min-height: {target - _FIELD_FRAME}px; min-width: {target}px; }}"
        )

    def status_sheet(self, target: int = 0) -> str:
        """Return a style sheet for the status bar and its zoom buttons."""
        return (
            f"QStatusBar {{ border-top: 1px solid {self.area_line.name()}; }}"
            "QToolButton { border: none; border-radius: 5px; padding: 3px 5px;"
            f" min-height: {max(target, 18)}px; min-width: {target}px; }}"
            f"QToolButton:hover {{ background: {self._rgba(self._text, 0.08)}; }}"
            f"QToolButton:pressed {{ background: {self._rgba(self._text, 0.14)}; }}"
            f"QToolButton#zoom {{ min-width: {max(target, 38)}px; }}"
            "QToolButton::menu-indicator { image: none; }"
        )

    @staticmethod
    def _rgba(color: QColor, alpha: float) -> str:
        """Return a CSS rgba() for ``color`` at ``alpha`` (0-1)."""
        return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha})"
