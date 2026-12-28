"""Tests for dressing the app in a theme."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from verdiclip.design import DARK, LIGHT, build_sheet
from verdiclip.settings import Theme
from verdiclip.shell import theme
from verdiclip.shell.theme import BASE_STYLE, ThemeManager


class FakeAccessibility:
    """Windows' contrast preference."""

    def __init__(self, preference: Qt.ContrastPreference) -> None:
        self._preference = preference

    def contrastPreference(self) -> Qt.ContrastPreference:  # noqa: N802 — Qt's name
        """Return the preference."""
        return self._preference


class FakeHints:
    """The Windows appearance settings the manager reads."""

    def __init__(
        self,
        scheme: Qt.ColorScheme = Qt.ColorScheme.Light,
        contrast: Qt.ContrastPreference = Qt.ContrastPreference.NoPreference,
    ) -> None:
        self._scheme = scheme
        self._accessibility = FakeAccessibility(contrast)

    def colorScheme(self) -> Qt.ColorScheme:  # noqa: N802 — Qt's name
        """Return the Windows mode."""
        return self._scheme

    def setColorScheme(self, scheme: Qt.ColorScheme) -> None:  # noqa: N802 — Qt's name
        """Record a forced mode; Unknown leaves Windows' own."""
        if scheme is not Qt.ColorScheme.Unknown:
            self._scheme = scheme

    def accessibility(self) -> FakeAccessibility:
        """Return the accessibility settings."""
        return self._accessibility


@pytest.fixture(autouse=True)
def restore_theme(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Leave the app as other tests expect it."""
    # Dialogs that earlier tests closed still exist, and restyling hundreds of
    # them takes minutes
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    yield
    del qapp
    monkeypatch.undo()
    ThemeManager.apply(Theme.SYSTEM)


def window_color() -> str:
    """Return the color new windows get."""
    return QApplication.palette().color(QPalette.ColorRole.Window).name().upper()


class TestThemeManager:
    """Tests for ThemeManager."""

    def test_each_theme_sets_its_own_look(self, qapp: QApplication) -> None:
        """UX-G-08: palette, style and sheet switch together, at once."""
        for choice, tokens in ((Theme.DARK, DARK), (Theme.LIGHT, LIGHT)):
            ThemeManager.apply(choice)
            assert window_color() == tokens.window
            assert qapp.styleSheet() == build_sheet(tokens)

    @pytest.mark.parametrize(
        ("scheme", "expected"),
        [(Qt.ColorScheme.Dark, DARK), (Qt.ColorScheme.Light, LIGHT)],
    )
    def test_match_windows_follows_its_mode(
        self,
        qtbot: QtBot,
        monkeypatch: pytest.MonkeyPatch,
        scheme: Qt.ColorScheme,
        expected: theme.Tokens,
    ) -> None:
        """UX-G-08: under Match Windows, a mode change restyles the app."""
        del qtbot
        ThemeManager.apply(Theme.SYSTEM)
        monkeypatch.setattr(
            theme.QGuiApplication, "styleHints", lambda: FakeHints(scheme)
        )

        ThemeManager.refresh_style()

        assert window_color() == expected.window

    def test_an_unchanged_theme_restyles_nothing(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Saving other settings doesn't repaint every open window."""
        del qtbot
        ThemeManager.apply(Theme.DARK)
        sheets: list[str] = []
        monkeypatch.setattr(QApplication, "setStyleSheet", sheets.append)

        ThemeManager.apply(Theme.DARK)

        assert sheets == []

    def test_contrast_themes_keep_the_users_colors(
        self, qapp: QApplication, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-G-12: a Windows contrast theme is not painted over."""
        ThemeManager.apply(Theme.DARK)
        high = FakeHints(contrast=Qt.ContrastPreference.HighContrast)
        monkeypatch.setattr(theme.QGuiApplication, "styleHints", lambda: high)

        ThemeManager.refresh_style()

        assert qapp.styleSheet() == ""
        # No color of ours is left, so every one is the platform's
        assert QApplication.palette().resolveMask() == 0

        monkeypatch.undo()
        ThemeManager.refresh_style()
        assert window_color() == DARK.window
        assert qapp.styleSheet()

    def test_windows_mode_changes_are_watched(self, qtbot: QtBot) -> None:
        """UX-G-08: the scheme signal reaches the manager."""
        del qtbot
        ThemeManager.apply(Theme.DARK)
        QApplication.setPalette(QPalette())
        ThemeManager._applied = ""

        QGuiApplication.styleHints().colorSchemeChanged.emit(Qt.ColorScheme.Dark)

        assert window_color() == DARK.window

    def test_without_a_widget_app_does_nothing(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only a widget application has a style to refresh."""
        del qtbot
        ThemeManager.apply(Theme.LIGHT)
        monkeypatch.setattr(theme.QApplication, "instance", lambda: None)
        monkeypatch.setattr(ThemeManager, "_applied", "")

        ThemeManager.refresh_style()

        assert ThemeManager._applied == ""
        assert BASE_STYLE == "fusion"
