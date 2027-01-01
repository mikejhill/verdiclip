"""Two-finger touchpad gestures from Windows' Direct Manipulation.

Without it Windows turns a scroll into wheel steps and a pinch into Ctrl and
whole wheel notches, which can only move an image in jumps. Browsers use Direct
Manipulation the same way: an invisible viewport follows the fingers, inertia
included, and its transform moves the real content.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import math
from dataclasses import dataclass, replace
from enum import IntEnum
from typing import Final, Protocol

from PySide6.QtCore import QElapsedTimer, QObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from verdiclip.platform.com import ComObject

logger = logging.getLogger(__name__)

DM_POINTERHITTEST: Final = 0x0250
_PT_TOUCHPAD: Final = 5
FRAME_MS: Final = 8  # Up to 120 frames a second
PINCH_LIMIT: Final = 1.08  # In one frame; doubling still takes only 80 ms
START_TIMEOUT_MS: Final = 5000  # Fingers may rest before they move

_CLSID_MANAGER: Final = "54e211b6-3650-4f75-8334-fa359598e1c5"
_IID_MANAGER: Final = "fbf5d3b4-70c7-4163-9322-5a6f660d6fbc"
_IID_UPDATE_MANAGER: Final = "b0ae62fd-be34-46e7-9caa-d361facbb9cc"
_IID_VIEWPORT: Final = "28b85a3d-60a0-48bd-9ba1-5ce8d9ea3a6d"
_IID_CONTENT: Final = "b89962cb-3d89-442b-bb58-5098fa0f9f16"
# Interaction, both translations with inertia, and scaling. Rails (0x100, 0x200)
# are left out: they hold a nearly straight pan to one axis, which suits a page of
# text but not an image.
_CONFIGURATION: Final = 0x1 | 0x2 | 0x4 | 0x10 | 0x20
_MANUAL_UPDATE: Final = 0x2
_SIZE: Final = 1000  # Of the viewport; its content only has to have some size


class Status(IntEnum):
    """``DIRECTMANIPULATION_STATUS``."""

    BUILDING = 0
    ENABLED = 1
    DISABLED = 2
    RUNNING = 3
    INERTIA = 4
    READY = 5
    SUSPENDED = 6


@dataclass(frozen=True, slots=True)
class Transform:
    """Where the fingers have taken the viewport's content, in screen pixels."""

    scale: float = 1.0
    x: float = 0.0
    y: float = 0.0


class Viewport(Protocol):
    """The part of Direct Manipulation a gesture needs."""

    def contact(self, pointer: int) -> None:
        """Follow the fingers known as ``pointer``."""

    def advance(self) -> tuple[Status, Transform]:
        """Move on one frame."""

    def rewind(self) -> None:
        """Put the content back where it started."""

    def stop(self) -> None:
        """End the gesture, inertia included."""

    def close(self) -> None:
        """Let go of the window."""


class GestureTarget(Protocol):
    """What a gesture moves."""

    @property
    def busy(self) -> bool:
        """True while other input holds the content, which must not slide away."""

    def pan_by(self, x: float, y: float) -> None:
        """Move the content by screen pixels."""

    def pinch_by(self, factor: float) -> None:
        """Zoom the content at the pointer."""

    def pinch_ended(self) -> None:
        """Finish what was put off while zooming."""


def is_touchpad(pointer: int) -> bool:
    """Return True if ``pointer`` is a touchpad contact (Windows only)."""
    kind = ctypes.c_uint32()
    known = ctypes.WinDLL("user32").GetPointerType(
        ctypes.c_uint32(pointer), ctypes.byref(kind)
    )
    return bool(known) and kind.value == _PT_TOUCHPAD


class NativeViewport:
    """An invisible Direct Manipulation viewport over a window."""

    def __init__(self, window: int) -> None:
        """Attach to the native ``window``; raise ``OSError`` if Windows cannot."""
        self._window = window
        self._objects: list[ComObject] = []
        self._active = False
        try:
            self._manager = self._keep(ComObject.create(_CLSID_MANAGER, _IID_MANAGER))
            self._updates = self._keep(self._manager.obtain(7, _IID_UPDATE_MANAGER))
            self._viewport = self._keep(
                self._manager.obtain(
                    8,
                    _IID_VIEWPORT,
                    (ctypes.c_void_p, ctypes.wintypes.HWND),
                    None,
                    window,
                )
            )
            self._viewport.call(22, (ctypes.c_int,), _CONFIGURATION)
            self._viewport.call(19, (ctypes.c_int,), _MANUAL_UPDATE)
            size = ctypes.wintypes.RECT(0, 0, _SIZE, _SIZE)
            self._viewport.call(
                12, (ctypes.POINTER(ctypes.wintypes.RECT),), ctypes.byref(size)
            )
            self._content = self._keep(self._viewport.obtain(16, _IID_CONTENT))
            self._manager.call(3, (ctypes.wintypes.HWND,), window)
            self._active = True
            self._viewport.call(3, ())
            self._update()
        except OSError:
            self.close()
            raise

    def _keep(self, made: ComObject) -> ComObject:
        """Remember ``made`` so that ``close`` releases it."""
        self._objects.append(made)
        return made

    def _update(self) -> None:
        """Let Direct Manipulation compute a frame."""
        self._updates.call(5, (ctypes.c_void_p,), None)

    def contact(self, pointer: int) -> None:
        """Follow the fingers known as ``pointer``."""
        self._viewport.call(5, (ctypes.c_uint32,), pointer)

    def advance(self) -> tuple[Status, Transform]:
        """Move on one frame."""
        self._update()
        status = ctypes.c_int()
        self._viewport.call(8, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(status))
        matrix = (ctypes.c_float * 6)()
        self._content.call(
            9, (ctypes.POINTER(ctypes.c_float), ctypes.wintypes.DWORD), matrix, 6
        )
        return Status(status.value), Transform(matrix[0], matrix[4], matrix[5])

    def rewind(self) -> None:
        """Put the content back where it started."""
        number = ctypes.c_float
        self._viewport.call(
            13,
            (number, number, number, number, ctypes.wintypes.BOOL),
            0.0,
            0.0,
            float(_SIZE),
            float(_SIZE),
            0,
        )

    def stop(self) -> None:
        """End the gesture, inertia included."""
        self._viewport.call(29, ())

    def close(self) -> None:
        """Let go of the window."""
        if self._active:
            self._active = False
            for release in (
                lambda: self._viewport.call(30, ()),
                lambda: self._manager.call(4, (ctypes.wintypes.HWND,), self._window),
            ):
                try:
                    release()
                except OSError:
                    logger.debug("Direct Manipulation did not let go", exc_info=True)
        while self._objects:
            self._objects.pop().release()


class TouchpadGestures(QObject):
    """Drive a viewport frame by frame and pass on how it moves.

    A gesture either pans or pinches. It may turn from a pan into a pinch, which
    Windows can take a moment to recognize, but a pinch never pans: the drift of
    the fingers would pull the image away from the pointer. A pinch recognized
    late starts with all its zoom so far (31% was measured), which is spread over
    a few frames.
    """

    def __init__(self, viewport: Viewport, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._viewport = viewport
        self._target: GestureTarget | None = None
        self._seen = Transform()  # Where the fingers are
        self._last = Transform()  # Where the target is
        self._pinching = False
        self._moving = False
        self._lost = False  # A failure left the content anywhere
        self._since = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self.step)

    @property
    def target(self) -> GestureTarget | None:
        """Return what a gesture or its inertia is moving."""
        return self._target

    def begin(self, pointer: int, target: GestureTarget) -> None:
        """Move ``target`` with the fingers known as ``pointer``."""
        self._end_pinch()
        self._last = self._seen
        self._target = target
        self._moving = False
        self._since.start()
        try:
            if self._lost:
                self._viewport.stop()
                self._rewind()
            self._viewport.contact(pointer)
        except OSError as error:
            self._fail(error)
            return
        self._timer.start()

    def step(self) -> None:
        """Advance one frame and move the target."""
        target = self._target
        if target is None:
            return
        if target.busy:
            self.cancel()
            return
        try:
            status, now = self._viewport.advance()
            self._move(target, now)
            if status in {Status.RUNNING, Status.INERTIA}:
                self._moving = True
            elif self._last.scale != self._seen.scale:
                pass  # Still catching up with a quick pinch
            elif self._moving or self._since.elapsed() > START_TIMEOUT_MS:
                self._finish()
        except OSError as error:
            self._fail(error)

    def cancel(self) -> None:
        """Stop moving the target at once."""
        if self._target is None:
            return
        try:
            self._viewport.stop()
            self._finish()
        except OSError as error:
            self._fail(error)

    def close(self) -> None:
        """Stop for good."""
        self._idle()
        self._viewport.close()

    def _move(self, target: GestureTarget, now: Transform) -> None:
        """Pass on the difference from the last frame."""
        if now.scale > 0:  # Windows sometimes reports nothing
            self._seen = now
        now, last = self._seen, self._last
        if now == last:
            return
        factor = now.scale / last.scale
        if not math.isclose(factor, 1.0, rel_tol=1e-5):
            step = min(max(factor, 1 / PINCH_LIMIT), PINCH_LIMIT)
            scale = now.scale if step == factor else last.scale * step
            self._last = replace(now, scale=scale)
            self._pinching = True
            target.pinch_by(step)
            return
        self._last = now
        if not self._pinching:
            target.pan_by(now.x - last.x, now.y - last.y)

    def _finish(self) -> None:
        """Rewind for the next gesture; the rewound frame moves nothing."""
        self._idle()
        if self._last != Transform():
            self._rewind()

    def _rewind(self) -> None:
        """Return the content to its start and measure from there."""
        self._viewport.rewind()
        _, now = self._viewport.advance()
        self._seen = self._last = now if now.scale > 0 else Transform()
        self._lost = False

    def _idle(self) -> None:
        """Forget the gesture."""
        self._timer.stop()
        self._end_pinch()
        self._target = None

    def _end_pinch(self) -> None:
        """Tell the target that the zoom has settled."""
        if self._pinching and self._target is not None:
            self._target.pinch_ended()
        self._pinching = False

    def _fail(self, error: OSError) -> None:
        """Give this gesture up; the next one tries again."""
        self._lost = True
        logger.warning("Lost a touchpad gesture", exc_info=error)
        self._idle()


def touchpad_gestures(window: QWidget) -> TouchpadGestures | None:
    """Return the gestures over ``window``, or None where wheel steps must do."""
    if QGuiApplication.platformName() != "windows":
        return None
    try:
        return TouchpadGestures(NativeViewport(int(window.winId())), window)
    except OSError:
        logger.warning("Touchpad gestures are unavailable", exc_info=True)
        return None
