"""Editing with fingers: one acts with the tool, two pan and zoom."""

from __future__ import annotations

import itertools
from collections.abc import Iterator

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QContextMenuEvent,
    QGuiApplication,
    QImage,
    QMouseEvent,
    QPointingDevice,
    QTouchEvent,
)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QFontComboBox,
    QMenu,
    QSpinBox,
    QToolBar,
    QToolButton,
    QWidget,
)
from pytestqt.qtbot import QtBot
from tests.ux.conftest import User

from verdiclip.document.annotations import Annotation, RectangleShape
from verdiclip.document.commands import AddAnnotations
from verdiclip.document.document import Document
from verdiclip.document.style import Style
from verdiclip.editor.canvas import KEYBOARD_POLL_MS, CanvasView
from verdiclip.editor.contracts import EditorOptions
from verdiclip.editor.factory import create_editor_window
from verdiclip.editor.session import EditorSession
from verdiclip.editor.style_bar import StyleBar
from verdiclip.editor.tools import ToolId
from verdiclip.editor.window import EditorWindow
from verdiclip.geometry import Rect
from verdiclip.output.delivery import ImageDelivery
from verdiclip.settings import EditorSettings, OutputSettings
from verdiclip.touch.action_bar import ActionBar
from verdiclip.touch.contact import TOUCH_SETTLE_MS

pytestmark = pytest.mark.ux

type Spot = tuple[float, float]


class Fingers:
    """Touch the canvas in viewport pixels, with Windows' repeated clicks."""

    _device: QPointingDevice | None = None

    def __init__(self, user: User) -> None:
        self.user = user
        self.canvas: CanvasView = user.window.canvas
        if Fingers._device is None:
            Fingers._device = QTest.createTouchDevice()
        self.device = Fingers._device

    @property
    def viewport(self) -> QWidget:
        """Return what is touched."""
        return self.canvas.viewport()

    @property
    def marks(self) -> tuple[Annotation, ...]:
        """Return the document's annotations."""
        return self.user.window.session.document.annotations

    def at(self, x: float, y: float) -> Spot:
        """Return the viewport position of image pixel (x, y)."""
        spot = self.user.view_point(x, y)
        return (spot.x(), spot.y())

    def down(self, at: Spot, finger: int = 0, held: Spot | None = None) -> None:
        """Put ``finger`` down, with finger 0 resting at ``held``."""
        event = QTest.touchEvent(self.viewport, self.device)
        if held is not None:
            event.move(0, _point(held), self.viewport)
        event.press(finger, _point(at), self.viewport).commit()

    def move(self, *spots: Spot) -> None:
        """Move finger 0, and finger 1 if given, in one event."""
        event = QTest.touchEvent(self.viewport, self.device)
        for finger, spot in enumerate(spots):
            event.move(finger, _point(spot), self.viewport)
        event.commit()

    def up(self, at: Spot, finger: int = 0) -> None:
        """Lift the last finger and repeat it as a click like Windows does."""
        QTest.touchEvent(self.viewport, self.device).release(
            finger, _point(at), self.viewport
        ).commit()
        self.repeat_as_mouse(at, Qt.MouseButton.LeftButton)

    def repeat_as_mouse(self, at: Spot, button: Qt.MouseButton) -> None:
        """Send the mouse events Windows makes of a touch."""
        spot = _point(at)
        target = self.viewport.childAt(spot) or self.viewport
        for kind, held in (
            (QEvent.Type.MouseButtonPress, button),
            (QEvent.Type.MouseMove, button),
            (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
            (QEvent.Type.MouseButtonDblClick, button),
        ):
            QApplication.sendEvent(
                target,
                QMouseEvent(
                    kind,
                    QPointF(target.mapFrom(self.viewport, spot)),
                    QPointF(self.viewport.mapToGlobal(spot)),
                    button,
                    held,
                    Qt.KeyboardModifier.NoModifier,
                    self.device,
                ),
            )

    def tap(self, at: Spot, roll: Spot = (0, 0)) -> None:
        """Tap, with the finger rolling by ``roll``."""
        end = (at[0] + roll[0], at[1] + roll[1])
        self.down(at)
        if roll != (0, 0):
            self.move(end)
        self.up(end)

    def drag(self, start: Spot, end: Spot) -> None:
        """Drag and lift."""
        self.down(start)
        self.move(((start[0] + end[0]) / 2, (start[1] + end[1]) / 2))
        self.move(end)
        self.up(end)

    def hold(self, at: Spot) -> None:
        """Hold still until Windows would call it a right-click, then lift."""
        self.down(at)
        QTest.qWait(QGuiApplication.styleHints().mousePressAndHoldInterval() + 20)
        QTest.touchEvent(self.viewport, self.device).release(
            0, _point(at), self.viewport
        ).commit()
        self.repeat_as_mouse(at, Qt.MouseButton.RightButton)
        QTest.qWait(TOUCH_SETTLE_MS + 40)

    def two(self, start: tuple[Spot, Spot], end: tuple[Spot, Spot]) -> None:
        """Move two fingers from ``start`` to ``end`` and lift both."""
        self.down(start[0])
        self.down(start[1], finger=1, held=start[0])
        for step in (0.25, 0.5, 0.75, 1.0):
            self.move(
                _between(start[0], end[0], step), _between(start[1], end[1], step)
            )
        QTest.touchEvent(self.viewport, self.device).release(
            1, _point(end[1]), self.viewport
        ).move(0, _point(end[0]), self.viewport).commit()
        self.up(end[0])

    def bar(self) -> ActionBar:
        """Return the crop buttons."""
        return self.viewport.findChildren(ActionBar)[0]

    def spot_of(self, label: str) -> Spot:
        """Return where the crop button ``label`` is."""
        button = next(b for b in self.bar().buttons if b.text() == label)
        spot = button.mapTo(self.viewport, button.rect().center())
        return (spot.x(), spot.y())


def _point(spot: Spot) -> QPoint:
    return QPoint(round(spot[0]), round(spot[1]))


def _between(a: Spot, b: Spot, t: float) -> Spot:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


@pytest.fixture
def fingers(user: User) -> Iterator[Fingers]:
    """Fingers on an editor showing the sample image."""
    yield Fingers(user)
    popup = QApplication.activePopupWidget()
    if popup is not None:
        popup.close()


@pytest.fixture
def box(fingers: Fingers) -> RectangleShape:
    """A rectangle on the image, not selected."""
    shape = RectangleShape(rect=Rect(60, 50, 120, 90), style=Style())
    session = fingers.user.window.session
    session.history.execute(AddAnnotations([shape], "Add"))
    session.selection.clear()
    fingers.user.window.activate_tool(ToolId.SELECT)
    return shape


def menu_labels() -> list[str]:
    """Return the open menu's commands."""
    menu = QApplication.activePopupWidget()
    assert isinstance(menu, QMenu)
    return [a.text().replace("&", "") for a in menu.actions() if a.text()]


class TestOneFinger:
    """UX-TCH-09: one finger is the current tool."""

    def test_drag_draws_with_the_tool(self, fingers: Fingers) -> None:
        """The shape spans the drag, once, despite the repeated mouse events."""
        fingers.user.window.activate_tool(ToolId.RECTANGLE)
        fingers.drag(fingers.at(50, 80), fingers.at(200, 180))
        (mark,) = fingers.marks
        assert mark.bounds.width == pytest.approx(150, abs=4)
        assert mark.bounds.height == pytest.approx(100, abs=4)

    def test_rolling_tap_selects_without_moving(
        self, fingers: Fingers, box: RectangleShape
    ) -> None:
        """A finger that rolls 7 px still only taps."""
        fingers.tap(fingers.at(60, 95), roll=(5, 5))
        session = fingers.user.window.session
        assert session.selected() == [box]

    def test_tap_on_nothing_clears_the_selection(
        self, fingers: Fingers, box: RectangleShape
    ) -> None:
        """Tapping elsewhere deselects, as a click does."""
        session = fingers.user.window.session
        session.selection.set([box.id])
        fingers.tap(fingers.at(350, 100))
        assert session.selected() == []

    def test_double_tap_edits_text(self, fingers: Fingers, box: RectangleShape) -> None:
        """Two taps close together start typing in the box."""
        assert fingers.marks == (box,)
        fingers.tap(fingers.at(120, 95))
        fingers.tap(fingers.at(122, 97))
        assert fingers.canvas.editors.is_open

    def test_two_taps_far_apart_do_not_edit(
        self, fingers: Fingers, box: RectangleShape
    ) -> None:
        """Quick taps in different places are two taps."""
        assert fingers.marks == (box,)
        fingers.tap(fingers.at(350, 250))
        fingers.tap(fingers.at(120, 95))
        assert not fingers.canvas.editors.is_open

    def test_counter_ignores_a_drag(self, fingers: Fingers) -> None:
        """A drag places no number; a tap places one."""
        fingers.user.window.activate_tool(ToolId.COUNTER)
        fingers.drag(fingers.at(100, 100), fingers.at(180, 160))
        assert fingers.marks == ()
        fingers.tap(fingers.at(100, 100))
        assert len(fingers.marks) == 1

    def test_contact_taken_away_leaves_nothing(self, fingers: Fingers) -> None:
        """An interrupted drag draws nothing, and the next drag works."""
        fingers.user.window.activate_tool(ToolId.RECTANGLE)
        fingers.down(fingers.at(50, 80))
        fingers.move(fingers.at(150, 150))
        assert fingers.canvas.gesture_active
        QApplication.sendEvent(
            fingers.viewport, QTouchEvent(QEvent.Type.TouchCancel, fingers.device)
        )
        assert not fingers.canvas.gesture_active
        assert fingers.marks == ()
        fingers.up(fingers.at(150, 150))
        assert fingers.marks == ()
        fingers.drag(fingers.at(50, 80), fingers.at(200, 180))
        assert len(fingers.marks) == 1

    def test_open_text_editor_keeps_its_touches(
        self, fingers: Fingers, box: RectangleShape
    ) -> None:
        """Touching the words being typed does not close their editor."""
        assert fingers.marks == (box,)
        fingers.tap(fingers.at(120, 95))
        fingers.tap(fingers.at(120, 95))
        fingers.tap(fingers.at(120, 95))
        assert fingers.canvas.editors.is_open


class TestTwoFingers:
    """UX-TCH-10: two fingers pan and zoom, and never draw."""

    def test_spreading_zooms_around_the_fingers(self, fingers: Fingers) -> None:
        """The zoom grows and the point between the fingers stays there."""
        fingers.user.window.activate_tool(ToolId.RECTANGLE)
        canvas = fingers.canvas
        canvas.set_zoom(3.0)
        before = canvas.zoom
        point = canvas.to_image(QPointF(400, 300))
        fingers.two(((350, 300), (450, 300)), ((250, 300), (550, 300)))
        assert canvas.zoom > before * 1.8
        at = canvas.to_view(point)
        assert at.x() == pytest.approx(400, abs=2)
        assert at.y() == pytest.approx(300, abs=2)
        assert fingers.marks == ()

    def test_one_large_movement_zooms(self, fingers: Fingers) -> None:
        """A pinch zooms even when Windows reports it in a single step."""
        canvas = fingers.canvas
        canvas.set_zoom(2.0)
        fingers.down((350, 300))
        fingers.down((450, 300), finger=1, held=(350, 300))
        fingers.move((250, 300), (550, 300))
        assert canvas.zoom == pytest.approx(2.0 * 300 / 124)

    def test_moving_together_pans_without_zooming(self, fingers: Fingers) -> None:
        """Fingers that drift a little apart only pan."""
        canvas = fingers.canvas
        canvas.set_zoom(4.0)
        point = canvas.to_image(QPointF(400, 300))
        fingers.two(((350, 300), (450, 300)), ((290, 250), (400, 250)))
        assert canvas.zoom == pytest.approx(4.0)
        at = canvas.to_view(point)
        assert at.x() == pytest.approx(345, abs=2)
        assert at.y() == pytest.approx(250, abs=2)

    def test_second_finger_abandons_the_shape(self, fingers: Fingers) -> None:
        """A shape under way is dropped, and the finger left draws nothing."""
        fingers.user.window.activate_tool(ToolId.RECTANGLE)
        fingers.down((200, 200))
        fingers.move((300, 300))
        fingers.down((500, 300), finger=1, held=(300, 300))
        QTest.touchEvent(fingers.viewport, fingers.device).release(
            1, QPoint(500, 300), fingers.viewport
        ).move(0, QPoint(300, 300), fingers.viewport).commit()
        fingers.move((400, 400))
        fingers.up((400, 400))
        assert fingers.marks == ()


class TestMenu:
    """UX-NAV-07 and UX-TCH-11: a right-click or a hold offers commands."""

    def test_hold_on_a_mark_offers_its_commands(
        self, fingers: Fingers, box: RectangleShape
    ) -> None:
        """Holding selects the mark; Delete in the menu removes it."""
        fingers.hold(fingers.at(60, 95))
        assert fingers.user.window.session.selected() == [box]
        assert menu_labels() == [
            "Edit text",
            "Copy",
            "Delete",
            "Bring forward",
            "Send backward",
        ]
        menu = QApplication.activePopupWidget()
        assert isinstance(menu, QMenu)
        actions = {a.text(): a for a in menu.actions()}
        assert menu.actionGeometry(actions["&Delete"]).height() >= 36
        actions["&Delete"].trigger()
        assert fingers.marks == ()

    def test_hold_elsewhere_offers_image_commands(self, fingers: Fingers) -> None:
        """Holding the bare image draws nothing and offers Paste."""
        fingers.user.window.activate_tool(ToolId.RECTANGLE)
        fingers.hold(fingers.at(300, 100))
        assert menu_labels() == ["Paste", "Select all", "Fit to window"]
        assert fingers.marks == ()

    def test_right_click_opens_the_same_menu(
        self, fingers: Fingers, box: RectangleShape, qtbot: QtBot
    ) -> None:
        """The mouse gets the menu too."""
        qtbot.mouseClick(
            fingers.viewport,
            Qt.MouseButton.RightButton,
            pos=fingers.user.view_point(60, 95),
        )
        assert fingers.user.window.session.selected() == [box]
        assert "Delete" in menu_labels()

    def test_right_click_keeps_a_wider_selection(
        self, fingers: Fingers, box: RectangleShape, qtbot: QtBot
    ) -> None:
        """With several marks selected the menu acts on all, without Edit text."""
        session = fingers.user.window.session
        other = RectangleShape(rect=Rect(220, 80, 50, 50), style=Style())
        session.history.execute(AddAnnotations([other], "Add"))
        session.selection.set([box.id, other.id])
        qtbot.mouseClick(
            fingers.viewport,
            Qt.MouseButton.RightButton,
            pos=fingers.user.view_point(60, 95),
        )
        assert len(session.selected()) == 2
        assert "Edit text" not in menu_labels()

    def test_right_click_during_a_drag_opens_nothing(
        self,
        fingers: Fingers,
        qtbot: QtBot,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A stray right-click does not interrupt drawing."""
        fingers.user.window.activate_tool(ToolId.RECTANGLE)
        qtbot.mousePress(
            fingers.viewport,
            Qt.MouseButton.LeftButton,
            pos=fingers.user.view_point(60, 95),
        )
        monkeypatch.setattr(
            QGuiApplication, "mouseButtons", lambda: Qt.MouseButton.LeftButton
        )
        qtbot.mouseClick(
            fingers.viewport,
            Qt.MouseButton.RightButton,
            pos=fingers.user.view_point(90, 95),
        )
        assert QApplication.activePopupWidget() is None

    @pytest.mark.parametrize("selected", [True, False])
    def test_menu_key(
        self, fingers: Fingers, box: RectangleShape, *, selected: bool
    ) -> None:
        """The menu key offers the selection's commands, or the image's."""
        if selected:
            fingers.user.window.session.selection.set([box.id])
        event = QContextMenuEvent(
            QContextMenuEvent.Reason.Keyboard, QPoint(5, 5), QPoint(5, 5)
        )
        QApplication.sendEvent(fingers.viewport, event)
        assert ("Delete" in menu_labels()) is selected


class TestHandles:
    """UX-TCH-12: handles a finger can use."""

    def test_handle_is_caught_beside_it_and_does_not_jump(
        self, fingers: Fingers, box: RectangleShape
    ) -> None:
        """Touching 14 px outside the corner resizes by the finger's travel."""
        fingers.user.window.session.selection.set([box.id])
        fingers.canvas.set_zoom(1.0)
        x, y = fingers.at(180, 140)
        fingers.drag((x + 10, y + 10), (x + 50, y + 40))
        (mark,) = fingers.marks
        assert mark.bounds.width == pytest.approx(box.bounds.width + 40, abs=2)
        assert mark.bounds.height == pytest.approx(box.bounds.height + 30, abs=2)

    def test_small_mark_can_still_be_moved(self, fingers: Fingers) -> None:
        """Its middle moves it although every handle is within reach."""
        session = fingers.user.window.session
        small = RectangleShape(rect=Rect(100, 100, 24, 24), style=Style(), text="x")
        session.history.execute(AddAnnotations([small], "Add"))
        session.selection.set([small.id])
        fingers.user.window.activate_tool(ToolId.SELECT)
        fingers.canvas.set_zoom(1.0)
        x, y = fingers.at(112, 112)
        fingers.drag((x, y), (x + 60, y + 30))
        (mark,) = fingers.marks
        assert mark.bounds.width == pytest.approx(small.bounds.width)
        assert mark.bounds.x == pytest.approx(small.bounds.x + 60, abs=2)

    def test_handles_grow_for_a_finger_and_shrink_for_the_mouse(
        self, fingers: Fingers, box: RectangleShape
    ) -> None:
        """Handles are redrawn to suit whatever touched last."""
        fingers.user.window.session.selection.set([box.id])
        QApplication.processEvents()
        small = fingers.user.screen_pixels()
        fingers.tap(fingers.at(60, 80))
        large = fingers.user.screen_pixels()
        assert large != small
        QTest.mouseMove(fingers.viewport, QPoint(3, 3))
        QTest.mouseMove(fingers.viewport, QPoint(5, 5))
        assert fingers.user.screen_pixels() == small


class TestCropButtons:
    """UX-TCH-13: a crop can be applied and dropped without a keyboard."""

    @pytest.fixture(autouse=True)
    def _frame(self, fingers: Fingers) -> None:
        fingers.user.window.activate_tool(ToolId.CROP)
        fingers.drag(fingers.at(100, 80), fingers.at(260, 180))

    def test_apply(self, fingers: Fingers) -> None:
        """Apply crops to the frame and the buttons go."""
        assert fingers.bar().isVisible()
        assert fingers.spot_of("Apply")[1] == fingers.spot_of("Cancel")[1]
        fingers.tap(fingers.spot_of("Apply"))
        crop = fingers.user.window.session.document.crop
        assert crop.width == pytest.approx(160, abs=4)
        assert not fingers.bar().isVisible()

    def test_cancel(self, fingers: Fingers) -> None:
        """Cancel drops the frame and keeps the image."""
        fingers.tap(fingers.spot_of("Cancel"))
        assert fingers.user.window.session.document.crop.width == 400
        assert not fingers.bar().isVisible()

    def test_sliding_off_a_button_presses_nothing(self, fingers: Fingers) -> None:
        """The frame stays when the finger leaves the button before lifting."""
        fingers.drag(fingers.spot_of("Apply"), (5, 5))
        assert fingers.user.window.session.document.crop.width == 400
        assert fingers.bar().isVisible()

    def test_buttons_hide_for_the_mouse(self, fingers: Fingers) -> None:
        """A mouse user sees the frame without buttons."""
        QTest.mouseMove(fingers.viewport, QPoint(3, 3))
        QTest.mouseMove(fingers.viewport, QPoint(5, 5))
        assert not fingers.bar().isVisible()


class TestLargeControls:
    """UX-TCH-14: a window's controls can be sized for a finger."""

    @pytest.fixture
    def windows(
        self, qtbot: QtBot, sample_image: QImage, output_settings: OutputSettings
    ) -> tuple[EditorWindow, EditorWindow]:
        """A regular window and a large one."""
        opened = []
        for large in (False, True):
            window = create_editor_window(
                EditorSession(Document(sample_image), EditorSettings()),
                ImageDelivery(output_settings),
                EditorOptions(large_controls=large),
            )
            qtbot.addWidget(window)
            window.resize(1300, 800)
            window.show()
            qtbot.waitExposed(window)
            window.activate_tool(ToolId.RECTANGLE)
            opened.append(window)
        QApplication.processEvents()
        regular, large_one = opened
        return regular, large_one

    def test_every_control_reaches_44_px(
        self, windows: tuple[EditorWindow, EditorWindow]
    ) -> None:
        """Buttons, fields, tabs and close buttons are large enough."""
        regular, large = windows
        controls: list[QWidget] = []
        for bar in large.findChildren(QToolBar):
            controls += [
                w
                for w in bar.findChildren(QWidget)
                if isinstance(w, (QToolButton, QSpinBox, QFontComboBox))
                and w.isVisible()
            ]
        close = large.tab_bar.tabButton(0, large.tab_bar.ButtonPosition.RightSide)
        assert len(controls) > 15
        assert min(w.height() for w in [*controls, close]) >= 44
        assert min(w.width() for w in controls) >= 44
        assert large.tab_bar.tabRect(0).height() >= 44
        assert large.menuBar().height() >= 44
        assert regular.menuBar().height() < large.menuBar().height()

    def test_style_controls_do_not_overlap(
        self, windows: tuple[EditorWindow, EditorWindow]
    ) -> None:
        """UX-TCH-14: a number field made larger pushes the next control along."""
        for window in windows:
            bar = window.findChild(StyleBar)
            assert isinstance(bar, StyleBar)
            row = bar.row
            placed = [w.geometry() for g in row.shown_groups for w in g.widgets]
            assert len(placed) > 5
            for one, following in itertools.pairwise(placed):
                assert one.right() < following.left()

    def test_switching_tools_does_not_move_the_canvas(
        self, windows: tuple[EditorWindow, EditorWindow]
    ) -> None:
        """The larger bar keeps its height too (UX-G-07)."""
        large = windows[1]
        tops = set()
        for tool in ToolId:
            large.activate_tool(tool)
            QApplication.processEvents()
            tops.add(large.canvas.mapTo(large, QPoint(0, 0)).y())
        assert len(tops) == 1


class TestTouchKeyboard:
    """UX-TCH-15: the touch keyboard does not cover the typing."""

    KEYBOARD = "verdiclip.platform.touch_keyboard.TouchKeyboard.area"

    @staticmethod
    def _covering(fingers: Fingers, from_y: int) -> Rect:
        """Return a keyboard covering the canvas from viewport row ``from_y``."""
        left = fingers.viewport.mapToGlobal(QPoint(0, from_y))
        return _physical(fingers, left, 3000, 2000)

    def test_keyboard_beside_the_text_moves_nothing(
        self,
        fingers: Fingers,
        box: RectangleShape,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A floating keyboard, or one on another monitor, covers no text."""
        before = fingers.at(box.rect.x, box.rect.y)
        editor = self._type(fingers)
        beside = editor.mapToGlobal(QPoint(editor.width() + 40, 0))
        covered = _physical(fingers, beside - QPoint(0, 50), 300, 200)
        monkeypatch.setattr(self.KEYBOARD, lambda _: covered)
        QTest.qWait(2 * KEYBOARD_POLL_MS + 50)
        assert fingers.at(box.rect.x, box.rect.y) == before

    def _type(self, fingers: Fingers) -> QWidget:
        """Double-tap the box and return its text editor."""
        fingers.tap(fingers.at(120, 95))
        fingers.tap(fingers.at(120, 95))
        editor = fingers.canvas.editors.widget
        assert editor is not None
        return editor

    def test_text_rises_above_it_and_returns(
        self,
        fingers: Fingers,
        box: RectangleShape,
        monkeypatch: pytest.MonkeyPatch,
        qtbot: QtBot,
    ) -> None:
        """The image moves up for the keyboard and back when it closes."""
        before = fingers.at(box.rect.x, box.rect.y)
        editor = self._type(fingers)
        top = editor.geometry().bottom() - 20
        monkeypatch.setattr(self.KEYBOARD, lambda _: self._covering(fingers, top))
        qtbot.waitUntil(lambda: editor.geometry().bottom() < top)
        assert fingers.at(box.rect.x, box.rect.y)[1] < before[1]
        monkeypatch.setattr(self.KEYBOARD, lambda _: None)
        qtbot.waitUntil(lambda: fingers.at(box.rect.x, box.rect.y) == before)

    def test_tall_text_keeps_its_caret_in_view(
        self,
        fingers: Fingers,
        box: RectangleShape,
        monkeypatch: pytest.MonkeyPatch,
        qtbot: QtBot,
    ) -> None:
        """Text that cannot fit above the keyboard shows the line being typed."""
        assert fingers.marks == (box,)
        editor = self._type(fingers)
        fingers.user.type_text("one two three four five six seven eight nine ten")
        fingers.user.key(Qt.Key.Key_Home, Qt.KeyboardModifier.ControlModifier)
        monkeypatch.setattr(self.KEYBOARD, lambda _: self._covering(fingers, 60))
        qtbot.waitUntil(lambda: _caret_bottom(editor) < 60)
        assert editor.geometry().bottom() > 60

    def test_finishing_by_a_tap_leaves_the_image_still(
        self,
        fingers: Fingers,
        box: RectangleShape,
        monkeypatch: pytest.MonkeyPatch,
        qtbot: QtBot,
    ) -> None:
        """The image returns only after the finger lifts."""
        before = fingers.at(box.rect.x, box.rect.y)
        editor = self._type(fingers)
        top = editor.geometry().bottom() - 20
        monkeypatch.setattr(self.KEYBOARD, lambda _: self._covering(fingers, top))
        qtbot.waitUntil(lambda: editor.geometry().bottom() < top)
        raised = fingers.at(box.rect.x, box.rect.y)
        fingers.down(fingers.at(350, 20))
        QTest.qWait(2 * KEYBOARD_POLL_MS + 50)
        assert fingers.at(box.rect.x, box.rect.y) == raised
        fingers.up(fingers.at(350, 20))
        assert not fingers.canvas.editors.is_open
        qtbot.waitUntil(lambda: fingers.at(box.rect.x, box.rect.y) == before)


def _physical(fingers: Fingers, corner: QPoint, width: int, height: int) -> Rect:
    """Return a logical area in physical pixels, as Windows reports it."""
    screen = fingers.canvas.screen()
    origin, scale = screen.geometry().topLeft(), screen.devicePixelRatio()
    offset = corner - origin
    return Rect(
        origin.x() + offset.x() * scale,
        origin.y() + offset.y() * scale,
        width * scale,
        height * scale,
    )


def _caret_bottom(editor: QWidget) -> float:
    """Return the caret's bottom in viewport pixels."""
    caret = editor.inputMethodQuery(Qt.InputMethodQuery.ImCursorRectangle)
    return editor.geometry().top() + QRectF(caret).bottom()
