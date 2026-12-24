"""Two fingers on a touchpad move the image as in a browser.

The viewport stands in for Direct Manipulation, which only real fingers can
drive; everything from Windows' hit-test message to the canvas is real.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QCursor, QGuiApplication, QImage, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot
from tests.ux.conftest import NO_MODS, User

from verdiclip.document.document import Document
from verdiclip.editor import window as window_module
from verdiclip.editor.canvas import CanvasView
from verdiclip.editor.contracts import EditorOptions
from verdiclip.editor.session import EditorSession
from verdiclip.editor.workspace import Workspace
from verdiclip.output.delivery import ImageDelivery
from verdiclip.platform.touchpad import (
    DM_POINTERHITTEST,
    Status,
    TouchpadGestures,
    Transform,
)
from verdiclip.settings import EditorSettings, OutputSettings

pytestmark = pytest.mark.ux

RUN = Status.RUNNING
GLIDE = Status.INERTIA
CENTER = (1500, 1000)


class FakeViewport:
    """Plays back what Direct Manipulation would report."""

    def __init__(self) -> None:
        self.frames: list[tuple[Status, Transform]] = []  # Of the next contact
        self.playing: list[tuple[Status, Transform]] = []
        self.now = Transform()
        self.contacts: list[int] = []
        self.stopped = self.closed = False
        self.broken = False

    def _check(self) -> None:
        if self.broken:
            message = "gone"
            raise OSError(message)

    def contact(self, pointer: int) -> None:
        """Note the contact."""
        self._check()
        self.contacts.append(pointer)
        self.playing = list(self.frames)

    def advance(self) -> tuple[Status, Transform]:
        """Play the next frame, then rest."""
        self._check()
        if not self.playing:
            return Status.READY, self.now
        status, self.now = self.playing.pop(0)
        return status, self.now

    def rewind(self) -> None:
        """Return to the start."""
        self.now = Transform()

    def stop(self) -> None:
        """End the gesture."""
        self._check()
        self.stopped = True
        self.playing.clear()

    def close(self) -> None:
        """Let go."""
        self.closed = True


class Touchpad:
    """Fingers over the middle of an image larger than its window."""

    def __init__(self, user: User, qtbot: QtBot, viewport: FakeViewport) -> None:
        self.user = user
        self.qtbot = qtbot
        self.viewport = viewport
        self.window = user.window
        self.canvas: CanvasView = user.window.canvas
        self.spot = user.view_point(*CENTER)
        QCursor.setPos(self.canvas.viewport().mapToGlobal(self.spot))

    @property
    def scrolled(self) -> tuple[int, int]:
        """Return the scroll position."""
        canvas = self.canvas
        return canvas.horizontalScrollBar().value(), canvas.verticalScrollBar().value()

    @property
    def gestures(self) -> TouchpadGestures:
        """Return the window's gestures."""
        gestures = self.window._touchpad
        assert gestures is not None
        return gestures

    def land(self, message: int = DM_POINTERHITTEST) -> None:
        """Put fingers down: Windows asks whose they are."""
        native = ctypes.wintypes.MSG(None, message, 0x20007, 0)
        address = ctypes.addressof(native)
        assert self.window.nativeEvent(b"windows_generic_MSG", address) == (False, 0)

    def play(self, *frames: tuple[Status, Transform]) -> None:
        """Make a gesture of ``frames`` and see it through."""
        self.viewport.frames = list(frames)
        self.land()
        self.qtbot.waitUntil(lambda: self.gestures.target is None)


@pytest.fixture
def touchpad(
    open_editor: Callable[[QImage], User],
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
) -> Touchpad:
    """A touchpad and an editor at 100%."""
    viewport = FakeViewport()
    monkeypatch.setattr(
        window_module,
        "touchpad_gestures",
        lambda window: TouchpadGestures(viewport, window),
    )
    monkeypatch.setattr(window_module, "is_touchpad", lambda pointer: pointer == 7)
    monkeypatch.setattr(
        QGuiApplication, "queryKeyboardModifiers", staticmethod(lambda: NO_MODS)
    )
    large = QImage(3000, 2000, QImage.Format.Format_RGB32)
    large.fill(Qt.GlobalColor.white)
    user = open_editor(large)
    user.shortcut("Ctrl+0")
    canvas = user.window.canvas
    canvas.horizontalScrollBar().setValue(1000)
    canvas.verticalScrollBar().setValue(600)
    return Touchpad(user, qtbot, viewport)


def test_fingers_pan_any_way_and_glide(touchpad: Touchpad) -> None:
    """UX-NAV-08: the image follows both axes at once, fractions included."""
    left, top = touchpad.scrolled
    ratio = touchpad.canvas.viewport().devicePixelRatioF()
    steps = [
        (RUN if i < 20 else GLIDE, Transform(1.0, -2.3 * i, 1.7 * i))
        for i in range(1, 41)
    ]
    touchpad.play(*steps)
    assert touchpad.scrolled[0] - left == pytest.approx(92 / ratio, abs=1)
    assert top - touchpad.scrolled[1] == pytest.approx(68 / ratio, abs=1)
    assert touchpad.canvas.zoom == 1.0
    assert touchpad.user.window.session.document.annotations == ()


def test_gestures_start_where_the_last_one_ended(touchpad: Touchpad) -> None:
    """UX-NAV-08: going back for the next gesture does not move the image."""
    left, _ = touchpad.scrolled
    ratio = touchpad.canvas.viewport().devicePixelRatioF()
    for _ in range(3):
        touchpad.play((RUN, Transform(x=-30.0)), (GLIDE, Transform(x=-60.0)))
    assert touchpad.scrolled[0] - left == pytest.approx(180 / ratio, abs=1)


@pytest.mark.parametrize("scale", [2.5, 0.8])
def test_pinch_zooms_at_the_pointer(touchpad: Touchpad, scale: float) -> None:
    """UX-NAV-08: zoom follows the fingers and their drift does not pan."""
    canvas = touchpad.canvas
    before = canvas.to_image(QPointF(touchpad.spot))
    seen: list[float] = []
    canvas.zoom_changed.connect(seen.append)
    steps = [
        (RUN, Transform(scale ** (i / 30), 9.0 * i, 5.0 * i)) for i in range(1, 31)
    ]
    touchpad.play(*steps, (GLIDE, Transform(scale, 900.0, 900.0)))
    assert canvas.zoom == pytest.approx(scale)
    assert len(seen) == 30
    assert canvas.to_image(QPointF(touchpad.spot)).distance_to(before) < 1.5
    canvas.grab()


def test_a_pan_can_become_a_pinch(touchpad: Touchpad) -> None:
    """UX-NAV-08: Windows may take a pinch for a pan at first."""
    touchpad.play(
        (RUN, Transform(1.0, -10.0, 0.0)),
        (RUN, Transform(1.2, -20.0, 0.0)),
        (RUN, Transform(1.5, -30.0, 0.0)),
        (RUN, Transform(0.0, 0.0, 0.0)),  # Windows sometimes reports nothing
    )
    assert touchpad.canvas.zoom == pytest.approx(1.5)


@pytest.mark.parametrize("scale", [1.312, 0.6])
def test_a_pinch_recognized_late_does_not_jump(
    touchpad: Touchpad, scale: float
) -> None:
    """UX-NAV-08: zoom gathered before recognition is spread over frames."""
    seen = [1.0]
    touchpad.canvas.zoom_changed.connect(seen.append)
    touchpad.play((RUN, Transform(scale)))
    assert touchpad.canvas.zoom == pytest.approx(scale)
    steps = [b / a for a, b in pairwise(seen)]
    assert all(0.92 < step < 1.081 for step in steps)


def test_new_contact_ends_the_glide(touchpad: Touchpad) -> None:
    """UX-NAV-08: fingers put down again take over from the inertia."""
    touchpad.viewport.frames = [(RUN, Transform(1.05)), (GLIDE, Transform(1.05))] * 50
    touchpad.land()
    touchpad.gestures.step()
    left, _ = touchpad.scrolled
    touchpad.viewport.frames = [(RUN, Transform(1.05, -40.0))]
    touchpad.land()
    touchpad.qtbot.waitUntil(lambda: touchpad.gestures.target is None)
    assert touchpad.canvas.zoom == pytest.approx(1.05)
    assert touchpad.scrolled[0] > left


def test_resting_fingers_do_not_wait_forever(
    touchpad: Touchpad, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A contact that never moves stops costing frames."""
    monkeypatch.setattr("verdiclip.platform.touchpad.START_TIMEOUT_MS", 30)
    touchpad.land()
    assert touchpad.gestures.target is not None
    touchpad.qtbot.waitUntil(lambda: touchpad.gestures.target is None)


def test_only_a_touchpad_over_the_image_counts(
    touchpad: Touchpad, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UX-NAV-08: elsewhere, with a key held, or mid-drag, the wheel applies."""
    viewport = touchpad.canvas.viewport()
    touchpad.land(message=0x0200)
    monkeypatch.setattr(window_module, "is_touchpad", lambda _: False)
    touchpad.land()
    monkeypatch.setattr(window_module, "is_touchpad", lambda _: True)
    QCursor.setPos(touchpad.window.mapToGlobal(QPoint(5, 5)))
    touchpad.land()
    QCursor.setPos(viewport.mapToGlobal(touchpad.spot))
    monkeypatch.setattr(
        QGuiApplication,
        "queryKeyboardModifiers",
        staticmethod(lambda: Qt.KeyboardModifier.ControlModifier),
    )
    touchpad.land()
    monkeypatch.setattr(
        QGuiApplication, "queryKeyboardModifiers", staticmethod(lambda: NO_MODS)
    )
    QTest.mousePress(viewport, Qt.MouseButton.MiddleButton, pos=touchpad.spot)
    touchpad.land()
    QTest.mouseRelease(viewport, Qt.MouseButton.MiddleButton, pos=touchpad.spot)
    assert touchpad.viewport.contacts == []
    touchpad.land()
    assert touchpad.viewport.contacts == [7]


def test_hiding_the_window_lets_go(touchpad: Touchpad) -> None:
    """A hidden window keeps nothing; showing it again starts afresh."""
    touchpad.viewport.frames = [(RUN, Transform(1.1))] * 1000
    touchpad.land()
    touchpad.window.hide()
    assert touchpad.viewport.closed
    assert touchpad.window._touchpad is None
    touchpad.window.show()
    assert touchpad.window._touchpad is not None


@pytest.mark.parametrize("broken", [False, True])
def test_changing_tabs_stops_the_glide(
    touchpad: Touchpad,
    tmp_path: Path,
    broken: bool,  # noqa: FBT001 - test case
) -> None:
    """UX-NAV-08: inertia never carries over to another image."""
    touchpad.viewport.frames = [(GLIDE, Transform(x=float(i))) for i in range(1000)]
    touchpad.land()
    touchpad.gestures.step()
    touchpad.viewport.broken = broken
    window = touchpad.window
    small = QImage(100, 100, QImage.Format.Format_RGB32)
    owner = window._workspace
    assert isinstance(owner, Workspace)
    owner.open_document(
        EditorSession(Document(small), EditorSettings()),
        ImageDelivery(OutputSettings(directory=tmp_path)),
        EditorOptions(title="Next"),
    )
    assert window.canvas is not touchpad.canvas
    assert touchpad.gestures.target is None
    assert touchpad.viewport.stopped is not broken


@pytest.mark.parametrize("landed", [False, True])
def test_a_failure_leaves_the_editor_working(
    touchpad: Touchpad,
    landed: bool,  # noqa: FBT001 - test case
) -> None:
    """Losing Direct Manipulation costs one gesture."""
    touchpad.viewport.broken = not landed
    touchpad.land()
    touchpad.viewport.broken = True
    touchpad.gestures.step()
    assert touchpad.gestures.target is None
    touchpad.viewport.broken = False
    touchpad.play((RUN, Transform(1.3)))
    assert touchpad.canvas.zoom == pytest.approx(1.3)


@pytest.mark.parametrize(
    "button", [Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton]
)
def test_a_drag_stops_the_glide(touchpad: Touchpad, button: Qt.MouseButton) -> None:
    """UX-NAV-08: the image does not slide away under a mark being drawn."""
    touchpad.viewport.frames = [(GLIDE, Transform(x=-float(i))) for i in range(1, 1000)]
    touchpad.land()
    touchpad.gestures.step()
    QTest.mousePress(touchpad.canvas.viewport(), button, pos=touchpad.spot)
    held = touchpad.scrolled
    touchpad.qtbot.wait(60)
    assert touchpad.scrolled == held
    assert touchpad.gestures.target is None
    QTest.mouseRelease(touchpad.canvas.viewport(), button, pos=touchpad.spot)


def test_a_failure_midway_does_not_move_the_next_gesture(touchpad: Touchpad) -> None:
    """The next gesture measures from a fresh start."""
    touchpad.viewport.frames = [(RUN, Transform(2.0, -300.0))]
    touchpad.land()
    touchpad.gestures.step()
    touchpad.viewport.broken = True
    touchpad.gestures.step()
    touchpad.viewport.broken = False
    zoom, left = touchpad.canvas.zoom, touchpad.scrolled[0]
    touchpad.play((RUN, Transform(1.0, -15.0)))
    assert touchpad.canvas.zoom == zoom
    assert 0 < touchpad.scrolled[0] - left <= 15


def test_nothing_reported_after_a_gesture_is_harmless(
    touchpad: Touchpad, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows' empty frame is never what the next gesture measures from."""

    def rewind() -> None:
        touchpad.viewport.now = Transform(0.0)

    monkeypatch.setattr(touchpad.viewport, "rewind", rewind)
    touchpad.play((RUN, Transform(1.05)))
    touchpad.play((RUN, Transform(1.05)))
    assert touchpad.canvas.zoom == pytest.approx(1.05**2)


def test_wheel_steps_still_pan_both_ways(touchpad: Touchpad) -> None:
    """UX-NAV-03: where Windows sends wheel steps, small ones add up."""
    canvas = touchpad.canvas
    left, top = touchpad.scrolled
    for step in [QPoint(0, -9), QPoint(-9, 0)] * 40:
        at = QPointF(touchpad.spot)
        event = QWheelEvent(
            at,
            QPointF(canvas.viewport().mapToGlobal(touchpad.spot)),
            QPoint(0, 0),
            step,
            Qt.MouseButton.NoButton,
            NO_MODS,
            Qt.ScrollPhase.NoScrollPhase,
            False,  # noqa: FBT003 — Qt's positional 'inverted'
        )
        QApplication.sendEvent(canvas.viewport(), event)
    assert touchpad.scrolled[0] - left == pytest.approx(216, abs=2)
    assert touchpad.scrolled[1] - top == pytest.approx(216, abs=2)
