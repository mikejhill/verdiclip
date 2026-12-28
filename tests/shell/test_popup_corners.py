"""Popups get rounded corners as they open; windows keep their own."""

from __future__ import annotations

import sys

import pytest
from PySide6.QtWidgets import QApplication, QMenu, QWidget
from pytestqt.qtbot import QtBot

from verdiclip.platform.window_corners import round_corners
from verdiclip.shell.popup_corners import PopupCorners


def test_menus_are_rounded_and_windows_are_not(qtbot: QtBot) -> None:
    """Only a top-level popup is passed to Windows, each time it shows."""
    rounded: list[int] = []

    def record(window: int) -> bool:
        rounded.append(window)
        return True

    window, menu = QWidget(), QMenu()
    qtbot.addWidget(window)
    qtbot.addWidget(menu)
    menu.addAction("Copy")
    corners = PopupCorners(rounder=record)
    window.installEventFilter(corners)
    menu.installEventFilter(corners)

    window.show()
    assert rounded == []
    menu.popup(window.mapToGlobal(window.rect().center()))
    assert rounded == [int(menu.winId())]
    menu.close()


def test_install_lives_as_long_as_the_app(qapp: QApplication) -> None:
    """The filter belongs to the application, which keeps it alive."""
    corners = PopupCorners.install(qapp)
    try:
        assert corners.parent() is qapp
    finally:
        qapp.removeEventFilter(corners)
        corners.deleteLater()


def test_a_refusal_is_not_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows 10 and other systems keep square corners without failing."""
    assert round_corners(0) is False
    monkeypatch.setattr(sys, "platform", "linux")
    assert round_corners(1) is False
