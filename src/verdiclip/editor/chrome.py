"""Theme-aware colors and styling for the editor's toolbars and canvas."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from PySide6.QtGui import QColor, QPalette

BUTTON_SIZE: Final = 28
BAR_PADDING: Final = 4
# What the app style sheet adds above and below a field's text
_FIELD_FRAME: Final = 8
TOUCH_TARGET: Final = 44
LIGHTNESS_MIDPOINT: Final = 128


@dataclass(frozen=True, slots=True)
class ControlSizes:
    """How large a window's controls are; set when it opens (UX-T9)."""

    button: int
    compact_button: int  # In the style bar
    icon: int
    tab: int
    target: int = 0  # Least height of everything else, 0 for the style's own


MOUSE_SIZES: Final = ControlSizes(
    button=BUTTON_SIZE, compact_button=24, icon=20, tab=38
)
# Buttons add 3 px of padding and border on each side
TOUCH_SIZES: Final = ControlSizes(
    button=TOUCH_TARGET - 6,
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

    def toolbar_sheet(self, button: int = BUTTON_SIZE) -> str:
        """Return a style sheet for tool and action buttons.

        The selected tool gets a soft accent tint under an accent-colored icon.
        The one primary action is filled. The overflow ("»") button is exempt
        from the button minimum so it fits in the bar's reserved slot.
        """
        hover = self._rgba(self._text, 0.08)
        pressed = self._rgba(self._text, 0.14)
        checked = self._rgba(self._accent, 0.22 if self.is_dark else 0.14)
        accent, ink = self._accent.name(), self._on_accent.name()
        accent_hover = self._accent.lighter(110)
        if not self.is_dark:
            accent_hover = self._accent.darker(110)
        hovered = accent_hover.name()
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
            "QToolButton:disabled { background: transparent; }"
            "QToolButton::menu-indicator { image: none; }"
            f"QToolButton#primaryAction {{ background: {accent}; color: {ink};"
            " font-weight: 600; padding: 2px 10px 2px 8px; }"
            f"QToolButton#primaryAction:hover {{ background: {hovered}; }}"
            f"QToolButton#primaryAction:focus {{ border-color: {self._text.name()}; }}"
            f"QToolButton#primaryAction:disabled {{ background: {hover};"
            f" color: {self._rgba(self._text, 0.4)}; }}"
            "QToolButton#qt_toolbar_ext_button { min-width: 0; min-height: 0;"
            " padding: 0; }"
        )

    @staticmethod
    def field_sheet(target: int) -> str:
        """Return a sheet that makes a bar's fields ``target`` high, if it is set."""
        if not target:
            return ""
        return (
            "QAbstractSpinBox, QComboBox"
            f" {{ min-height: {target - _FIELD_FRAME}px; min-width: {target}px; }}"
        )

    def status_sheet(self, target: int = 0) -> str:
        """Return a style sheet for the status bar's zoom buttons."""
        return (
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
