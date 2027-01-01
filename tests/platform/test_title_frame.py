"""The title bar a window draws itself: what Windows is told about it."""

from __future__ import annotations

import ctypes
import ctypes.wintypes

import pytest

from verdiclip.platform import title_frame
from verdiclip.platform.title_frame import FrameArea, TitleFrame

WINDOW = 7
MAXIMIZE = int(FrameArea.MAXIMIZE)
LEFT_BORDER = 10
CAPTION = 31
BORDER = 8


class Host:
    """A window with a maximize button everywhere, unless told otherwise."""

    def __init__(self) -> None:
        self.area = FrameArea.MAXIMIZE
        self.asked: list[tuple[float, float]] = []
        self.states: list[tuple[bool, bool]] = []
        self.toggles = 0

    def frame_area(self, x: float, y: float) -> FrameArea:
        """Record the spot."""
        self.asked.append((x, y))
        return self.area

    def show_maximize_state(self, *, hovered: bool, pressed: bool) -> None:
        """Record how the button looks."""
        self.states.append((hovered, pressed))

    def toggle_maximized(self) -> None:
        """Count toggles."""
        self.toggles += 1


class Api:
    """Windows, with a 31 px caption and 8 px borders."""

    def __init__(self) -> None:
        self.maximized = False
        self.taskbar = (0, 0, 0, 0)
        self.hit = int(FrameArea.CONTENT)
        self.watched: list[int] = []
        self.stripped: list[int] = []
        self.menus: list[tuple[int, int]] = []

    def default(self, message: ctypes.wintypes.MSG) -> int:
        """Measure or hit-test like an ordinary window."""
        if message.message == title_frame.WM_NCHITTEST:
            return self.hit
        area = ctypes.wintypes.RECT.from_address(message.lParam)
        area.left += BORDER
        area.top += CAPTION
        area.right -= BORDER
        area.bottom -= BORDER
        return 0

    def is_maximized(self, handle: int) -> bool:
        """Return the configured state."""
        assert handle == WINDOW
        return self.maximized

    def top_overhang(self, handle: int) -> int:
        """Return the border's thickness."""
        assert handle == WINDOW
        return BORDER

    def hidden_taskbar(self, handle: int) -> tuple[int, int, int, int]:
        """Return the configured room."""
        assert handle == WINDOW
        return self.taskbar

    def to_client(self, handle: int, parameter: int) -> tuple[int, int]:
        """Return a spot made from the parameter."""
        assert handle == WINDOW
        return parameter, parameter + 1

    def watch_leave(self, handle: int) -> None:
        """Record the request."""
        self.watched.append(handle)

    def show_menu(self, handle: int, parameter: int) -> None:
        """Record the request."""
        self.menus.append((handle, parameter))

    def strip_caption(self, handle: int) -> None:
        """Record the request."""
        self.stripped.append(handle)


class Frame:
    """A title frame between a fake window and a fake Windows."""

    def __init__(self) -> None:
        self.host = Host()
        self.api = Api()
        self.frame = TitleFrame(self.host, self.api)
        self.frame.adopt(WINDOW)

    def send(self, kind: int, word: int = 0, long: int = 0) -> int | None:
        """Send one message."""
        message = ctypes.wintypes.MSG(
            hWnd=WINDOW, message=kind, wParam=word, lParam=long
        )
        return self.frame.handle(message)

    def measure(self) -> tuple[int, int, int, int]:
        """Return the contents' area of a window at (0, 0, 800, 600)."""
        area = ctypes.wintypes.RECT(0, 0, 800, 600)
        assert self.send(title_frame.WM_NCCALCSIZE, 1, ctypes.addressof(area)) == 0
        return area.left, area.top, area.right, area.bottom


@pytest.fixture
def frame() -> Frame:
    """A frame at rest."""
    return Frame()


def test_contents_gain_the_title_strip_and_nothing_else(frame: Frame) -> None:
    """Windows keeps its other borders, which resize the window from outside."""
    assert frame.measure() == (BORDER, 0, 800 - BORDER, 600 - BORDER)


def test_maximized_contents_start_at_the_top_of_the_monitor(frame: Frame) -> None:
    """A maximized window reaches past its monitor by its border."""
    frame.api.maximized = True
    assert frame.measure() == (BORDER, BORDER, 800 - BORDER, 600 - BORDER)


def test_maximized_contents_leave_room_for_a_hiding_taskbar(frame: Frame) -> None:
    """Without it, the taskbar could not be brought back."""
    frame.api.maximized = True
    frame.api.taskbar = (1, 2, 3, 4)
    assert frame.measure() == (
        BORDER + 1,
        BORDER + 2,
        800 - BORDER - 3,
        600 - BORDER - 4,
    )


def test_hiding_taskbar_does_not_matter_to_an_ordinary_window(frame: Frame) -> None:
    """Only a maximized window covers it."""
    frame.api.taskbar = (1, 2, 3, 4)
    assert frame.measure() == (BORDER, 0, 800 - BORDER, 600 - BORDER)


def test_windows_own_borders_still_resize(frame: Frame) -> None:
    """The host is asked only about its contents."""
    frame.api.hit = LEFT_BORDER
    assert frame.send(title_frame.WM_NCHITTEST, long=5) == LEFT_BORDER
    assert frame.host.asked == []


@pytest.mark.parametrize("area", list(FrameArea))
def test_host_says_what_its_title_bar_is(frame: Frame, area: FrameArea) -> None:
    """Its answer reaches Windows as a hit code."""
    frame.host.area = area
    assert frame.send(title_frame.WM_NCHITTEST, long=5) == int(area)
    assert frame.host.asked == [(5, 6)]


def test_maximize_button_lights_up_and_goes_out(frame: Frame) -> None:
    """Qt sees none of it, because Windows keeps the button's messages."""
    assert frame.send(title_frame.WM_NCMOUSEMOVE, MAXIMIZE) is None
    assert frame.api.watched == [WINDOW]
    assert frame.send(title_frame.WM_NCMOUSELEAVE) is None
    assert frame.host.states == [(True, False), (False, False)]


def test_maximize_button_works_on_release(frame: Frame) -> None:
    """A press alone does nothing, as on any button."""
    assert frame.send(title_frame.WM_NCLBUTTONDOWN, MAXIMIZE) == 0
    assert frame.host.toggles == 0
    assert frame.send(title_frame.WM_NCLBUTTONUP, MAXIMIZE) == 0
    assert frame.host.toggles == 1
    assert frame.host.states == [(True, True), (True, False)]


def test_second_press_of_a_double_click_counts(frame: Frame) -> None:
    """Quick clicks maximize, then restore."""
    for press in (title_frame.WM_NCLBUTTONDOWN, title_frame.WM_NCLBUTTONDBLCLK):
        assert frame.send(press, MAXIMIZE) == 0
        assert frame.send(title_frame.WM_NCLBUTTONUP, MAXIMIZE) == 0
    assert frame.host.toggles == 2


def test_press_that_leaves_the_button_is_abandoned(frame: Frame) -> None:
    """Returning to it with the button up must not click it."""
    frame.send(title_frame.WM_NCLBUTTONDOWN, MAXIMIZE)
    frame.send(title_frame.WM_NCMOUSEMOVE, int(FrameArea.DRAG))
    frame.send(title_frame.WM_NCLBUTTONUP, MAXIMIZE)
    assert frame.host.toggles == 0


def test_dragging_the_bar_is_left_to_windows(frame: Frame) -> None:
    """So moving, snapping, and double-clicking work as in any window."""
    drag = int(FrameArea.DRAG)
    for kind in (
        title_frame.WM_NCLBUTTONDOWN,
        title_frame.WM_NCLBUTTONUP,
        title_frame.WM_NCLBUTTONDBLCLK,
    ):
        assert frame.send(kind, drag) is None
    assert frame.host.toggles == 0


@pytest.mark.parametrize("area", [FrameArea.DRAG, FrameArea.MENU])
def test_right_click_opens_the_system_menu(frame: Frame, area: FrameArea) -> None:
    """Windows would do nothing, having no caption there."""
    assert frame.send(title_frame.WM_NCRBUTTONUP, int(area), 5) == 0
    assert frame.api.menus == [(WINDOW, 5)]


def test_right_click_on_the_maximize_button_does_nothing(frame: Frame) -> None:
    """It is a button, not a part of the bar."""
    assert frame.send(title_frame.WM_NCRBUTTONUP, MAXIMIZE) is None
    assert frame.api.menus == []


def test_other_messages_are_left_alone(frame: Frame) -> None:
    """Including a measurement that carries no areas."""
    assert frame.send(0x0200) is None
    assert frame.send(title_frame.WM_NCCALCSIZE, 0) is None


def test_new_window_gives_up_its_caption(frame: Frame) -> None:
    """Windows creates it with one."""
    assert frame.api.stripped == [WINDOW]


def test_window_keeps_its_caption_until_adopted(frame: Frame) -> None:
    """Qt would take contents that grew during creation for the size asked for."""
    frame.frame.adopt(WINDOW + 1)
    assert frame.send(title_frame.WM_NCCALCSIZE, 1) is None


def test_no_frame_without_windows(frame: Frame, qapp: object) -> None:
    """The test platform has no native frames."""
    del qapp
    assert title_frame.title_frame(frame.host) is None
