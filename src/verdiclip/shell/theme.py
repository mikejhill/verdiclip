"""Apply the light, dark, or system color scheme."""

from __future__ import annotations

from typing import ClassVar, Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

from verdiclip.design import DARK, LIGHT, Tokens, build_palette, build_sheet
from verdiclip.settings import Theme

BASE_STYLE: Final = "fusion"


class ThemeManager:
    """Switch the whole app between light, dark, and the Windows setting."""

    SCHEMES: ClassVar[dict[Theme, Qt.ColorScheme]] = {
        Theme.SYSTEM: Qt.ColorScheme.Unknown,
        Theme.LIGHT: Qt.ColorScheme.Light,
        Theme.DARK: Qt.ColorScheme.Dark,
    }
    _watching: ClassVar[bool] = False
    _theme: ClassVar[Theme] = Theme.SYSTEM
    _native_style: ClassVar[str] = ""
    # What is applied now, so an unchanged theme doesn't restyle every window
    _applied: ClassVar[str] = ""

    @classmethod
    def apply(cls, theme: Theme) -> None:
        """Apply ``theme`` to every window immediately."""
        hints = QGuiApplication.styleHints()
        if not cls._watching:
            # Also catches Windows switching modes under "Match Windows"
            hints.colorSchemeChanged.connect(cls.refresh_style)
            accessibility = hints.accessibility()
            accessibility.contrastPreferenceChanged.connect(cls.refresh_style)
            cls._watching = True
        cls._theme = theme
        cls.refresh_style()

    @classmethod
    def refresh_style(cls) -> None:
        """Dress the app in VerdiClip's look for the current color scheme.

        A Windows contrast theme is the user's own choice of colors, so it gets
        the native style and palette instead.
        """
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            return
        hints = QGuiApplication.styleHints()
        contrast = hints.accessibility().contrastPreference()
        native = contrast is Qt.ContrastPreference.HighContrast
        # Forcing light or dark would also change the contrast theme's colors
        hints.setColorScheme(cls.SCHEMES[Theme.SYSTEM if native else cls._theme])
        dark = cls._theme is Theme.DARK or (
            cls._theme is Theme.SYSTEM and hints.colorScheme() is Qt.ColorScheme.Dark
        )
        tokens: Tokens = DARK if dark else LIGHT
        wanted = "native" if native else tokens.name
        if wanted == cls._applied and (native or app.styleSheet()):
            return
        cls._native_style = cls._native_style or app.style().name()
        cls._applied = wanted
        if native:
            app.setStyleSheet("")
            app.setStyle(QStyleFactory.create(cls._native_style))
            app.setPalette(QPalette())  # An empty one stands for Windows' own
            return
        if app.style().name() != BASE_STYLE:
            app.setStyle(QStyleFactory.create(BASE_STYLE))
        app.setPalette(build_palette(tokens))
        app.setStyleSheet(build_sheet(tokens))
