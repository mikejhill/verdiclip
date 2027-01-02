"""UX-CAP-23: screenshots taken after a delay."""

from __future__ import annotations

from dataclasses import replace
from typing import override

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu, QSpinBox
from pytestqt.qtbot import QtBot
from tests.ux.test_app_journeys import App, AppFactory
from tests.ux.test_app_journeys import (
    make_app as make_app,  # noqa: PLC0414 - pytest fixture
)
from tests.ux.test_capture_journeys import FakeDesktop
from tests.ux.test_ctl_journeys import prepare

from verdiclip.automation.capturing import CaptureSpec
from verdiclip.automation.protocol import AutomationError, ErrorCode
from verdiclip.capture.grabber import FrozenScreen
from verdiclip.capture.scrolling import CANCELLED, ScrollResult
from verdiclip.geometry import Point
from verdiclip.settings import CaptureSettings, Settings
from verdiclip.shell.settings_dialog import SettingsDialog

pytestmark = pytest.mark.ux

ONE_SECOND = Settings(capture=CaptureSettings(delay_seconds=1))


def finish_wait(app: App) -> None:
    """Let the countdown's time run out now."""
    countdown = app.controller.countdown
    assert countdown.active
    countdown._deadline = 0
    countdown._timer.timeout.emit()


def test_hotkey_waits_then_freezes_what_is_on_screen(
    make_app: AppFactory,
    qtbot: QtBot,
) -> None:
    """The screen is frozen when the time is up, and a drag captures an area."""
    desktop = FakeDesktop()
    app = make_app(ONE_SECOND, screens=desktop)

    app.press_hotkey("delayed")

    badge = app.controller.countdown.badge
    assert badge is not None
    assert badge.isVisible()
    assert not app.controller.capture.is_selecting
    assert desktop.frames == 0
    qtbot.waitUntil(lambda: bool(app.controller.capture.overlays), timeout=5000)
    assert desktop.frames == 1
    assert not app.controller.countdown.active
    overlay = app.controller.capture.overlays[0]
    QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
    QTest.mouseMove(overlay, QPoint(60, 50))
    QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(119, 69))
    image = app.controller.editors[0].session.document.image
    assert (image.width(), image.height()) == (100, 50)


def test_open_menu_is_in_the_frozen_screen(
    make_app: AppFactory,
    qtbot: QtBot,
) -> None:
    """A menu opened during the wait is still open when the screen freezes."""
    menu = QMenu()
    qtbot.addWidget(menu)
    menu.addAction("Item")
    seen: list[bool] = []

    class Desktop(FakeDesktop):
        @override
        def freeze(self) -> FrozenScreen:
            seen.append(menu.isVisible())
            return FakeDesktop.freeze(self)

    app = make_app(screens=Desktop())
    app.controller.tray.delay_menu.actions()[0].trigger()
    menu.popup(QPoint(10, 10))
    finish_wait(app)
    qtbot.waitUntil(lambda: bool(app.controller.capture.overlays))

    assert seen == [True]


def test_hotkey_again_cancels(make_app: AppFactory) -> None:
    """A second press ends the countdown and nothing is captured."""
    app = make_app()
    app.press_hotkey("delayed")
    app.press_hotkey("delayed")

    assert not app.controller.countdown.active
    assert app.controller.countdown.badge is None
    assert app.controller.tray.action("delayed").text() == "Capture after a delay"


def test_tray_cancels(make_app: AppFactory) -> None:
    """The tray's entry cancels while a countdown runs."""
    app = make_app()
    app.controller.capture_delayed(10)
    app.controller.tray.action("delayed").trigger()

    assert not app.controller.countdown.active


@pytest.mark.parametrize("other", ["region", "scrolling"])
def test_another_capture_replaces_the_countdown(
    make_app: AppFactory,
    other: str,
) -> None:
    """A capture started meanwhile runs at once, and no second one follows."""
    app = make_app()
    app.press_hotkey("delayed")
    app.press_hotkey(other)

    assert not app.controller.countdown.active
    scrolling = app.controller._scrolling
    assert app.controller.capture.is_selecting is (other == "region")
    assert scrolling.busy is (other == "scrolling")


@pytest.mark.parametrize("other", ["region", "scrolling"])
def test_delay_replaces_a_selection(
    make_app: AppFactory,
    other: str,
) -> None:
    """Asking for a delay while choosing closes the overlay and counts down."""
    app = make_app()
    app.press_hotkey(other)
    app.press_hotkey("delayed")

    assert app.controller.countdown.active
    assert not app.controller.capture.is_selecting
    assert not app.controller._scrolling.busy


def test_ctl_and_updates_wait(make_app: AppFactory) -> None:
    """`ctl capture` answers busy, and an automatic update is put off."""
    app = make_app()
    app.controller.capture_delayed(3)

    with pytest.raises(AutomationError) as caught:
        app.controller.automation_capture(
            CaptureSpec.from_params({"mode": "fullscreen"})
        )

    assert caught.value.code is ErrorCode.BUSY
    assert app.controller._defer_automatic_install()


def test_shutdown_ends_the_countdown(make_app: AppFactory) -> None:
    """Exiting removes the badge, and no new countdown starts."""
    app = make_app()
    app.controller.capture_delayed(3)
    app.controller.shutdown()
    app.controller.capture_delayed(3)

    assert not app.controller.countdown.active
    assert app.controller.countdown.badge is None


def test_delay_is_set_in_settings(
    make_app: AppFactory,
    qtbot: QtBot,
) -> None:
    """Settings → Capture changes the hotkey's delay and the tray at once."""
    app = make_app()
    dialog = SettingsDialog(app.controller.settings)
    qtbot.addWidget(dialog)
    box = next(
        b for b in dialog.findChildren(QSpinBox) if "Delayed" in b.accessibleName()
    )
    assert box.value() == 5
    assert not dialog.apply_button.isEnabled()
    box.setValue(8)
    assert dialog.apply_button.isEnabled()
    app.controller.apply_settings(dialog.result_settings())
    app.press_hotkey("delayed")

    badge = app.controller.countdown.badge
    assert badge is not None
    assert badge.text().startswith("Capturing in 8 ")
    texts = [a.text() for a in app.controller.tray.delay_menu.actions()]
    assert "8 seconds\tCtrl+Shift+PrtSc" in texts
    assert replace(app.store.load().capture, delay_seconds=5) == CaptureSettings()


def test_scrolling_hotkey_ends_the_countdown_while_an_old_capture_stops(
    make_app: AppFactory,
) -> None:
    """A scrolling helper that is slow to stop doesn't let the delay fire."""
    app = make_app()
    helper = prepare(app)
    scrolling = app.controller._scrolling
    scrolling.start_at(Point(30, 40), "Panel")
    scrolling._launch.timeout.emit()
    app.controller.capture_delayed(3)
    assert scrolling.busy
    assert app.controller.countdown.active

    app.controller.capture_scrolling()

    assert not app.controller.countdown.active
    helper.finished.emit(ScrollResult(None, CANCELLED, 0))
    assert not scrolling.busy
    assert not app.controller.capture.is_selecting
