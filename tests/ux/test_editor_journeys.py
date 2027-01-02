"""Editor journeys from the UX contract, driven with real input events."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import (
    QAction,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QImage,
    QWheelEvent,
)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QFontComboBox,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QTextEdit,
    QToolButton,
    QWidget,
)
from pytestqt.qtbot import QtBot
from tests.editor.test_close_prompt import REAL_ASK, answer_when_open
from tests.ux.conftest import NO_MODS, Pixels, User

from verdiclip.document.annotations import TextNote
from verdiclip.document.rich_text import TextSpan
from verdiclip.document.style import BLACK, WHITE, Color, HAlign, VAlign
from verdiclip.editor.close_prompt import CloseChoice, ClosePrompt
from verdiclip.editor.session import ToolId
from verdiclip.editor.style_bar import StyleBar
from verdiclip.geometry import Point, Rect
from verdiclip.render.renderer import QtConvert, Renderer
from verdiclip.settings import OutputSettings

pytestmark = pytest.mark.ux

CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


class TestQuickPath:
    """The shortest path from capture to clipboard."""

    def test_draw_arrow_then_enter_copies_and_closes(
        self, user: User, clipboard: Callable[[], QImage], qtbot: QtBot
    ) -> None:
        """A, drag, Esc, Esc, Enter → clipboard holds the arrow and the editor closes.

        UX-OUT-07, UX-TL-04.
        """
        user.snap("opened")
        user.key(Qt.Key.Key_A)
        user.drag((100, 250), (250, 120))
        user.snap("arrow drawn")
        user.key(Qt.Key.Key_Escape)
        user.key(Qt.Key.Key_Escape)

        user.key(Qt.Key.Key_Return)

        copied = clipboard()
        assert copied.size() == QImage(400, 300, QImage.Format.Format_RGB32).size()
        assert Pixels.is_reddish(Pixels.at(copied, 242, 127))
        qtbot.waitUntil(lambda: not user.window.isVisible())

    def test_ctrl_c_without_selection_copies_image(
        self, user: User, clipboard: Callable[[], QImage]
    ) -> None:
        """UX-OUT-01: Ctrl+C with nothing selected copies the whole image."""
        user.key(Qt.Key.Key_R)
        user.drag((10, 10), (100, 100))
        user.key(Qt.Key.Key_Escape)  # Skip the label
        user.key(Qt.Key.Key_Escape)  # Back to Select with nothing selected

        user.shortcut("Ctrl+C")

        assert Pixels.is_reddish(Pixels.at(clipboard(), 10, 50))
        assert "copied" in user.status_text().lower()


class TestEscape:
    """Escape backs out exactly one level."""

    def test_escape_steps_back_one_level(self, user: User) -> None:
        """Esc closes the label editor, then returns to Select with nothing selected.

        UX-SEL-09, UX-G-01, UX-TL-13.
        """
        user.key(Qt.Key.Key_R)
        user.drag((20, 20), (120, 120))
        session = user.window.session
        editors = user.window.canvas.editors
        assert editors.is_open, "drawing a box should open its label editor"

        user.key(Qt.Key.Key_Escape)
        after_first = (editors.is_open, len(session.selection))
        user.key(Qt.Key.Key_Escape)
        after_second = (
            len(session.selection),
            user.window.action("tool_select").isChecked(),
        )
        user.key(Qt.Key.Key_Escape)  # At rest: changes nothing

        assert after_first == (False, 1)
        assert after_second == (0, True)
        assert len(session.selection) == 0
        assert len(session.document.annotations) == 1
        assert user.window.isVisible()
        assert user.window.action("tool_select").isChecked()
        assert Pixels.is_reddish(Pixels.at(user.window.flattened(), 20, 70))

    def test_two_escapes_after_typing_text_reach_select(self, user: User) -> None:
        """Esc finishes typing; a second Esc returns to Select and deselects.

        UX-SEL-09.
        """
        user.key(Qt.Key.Key_T)
        user.click((60, 150))
        user.type_text("Hi")

        user.key(Qt.Key.Key_Escape)
        user.key(Qt.Key.Key_Escape)

        assert user.window.action("tool_select").isChecked()
        assert len(user.window.session.selection) == 0
        assert len(user.window.session.document.annotations) == 1

    def test_escape_mid_drag_abandons_the_gesture(self, user: User) -> None:
        """UX-SEL-09: Esc during a rubber band selects nothing and keeps Select."""
        user.key(Qt.Key.Key_R)
        user.drag((20, 20), (120, 120))
        user.key(Qt.Key.Key_Escape)  # Skip the label
        user.key(Qt.Key.Key_Escape)  # Rest
        viewport = user.window.canvas.viewport()
        QTest.mousePress(
            viewport, Qt.MouseButton.LeftButton, NO_MODS, user.view_point(5, 5)
        )
        QTest.mouseMove(viewport, user.view_point(200, 200))

        user.key(Qt.Key.Key_Escape)
        QTest.mouseRelease(
            viewport, Qt.MouseButton.LeftButton, NO_MODS, user.view_point(200, 200)
        )

        assert len(user.window.session.selection) == 0
        assert user.window.action("tool_select").isChecked()

    def test_changing_to_select_clears_the_selection(self, user: User) -> None:
        """Keyboard model: V after drawing deselects, like any change of tool."""
        user.key(Qt.Key.Key_R)
        user.drag((20, 20), (120, 120))
        user.key(Qt.Key.Key_Escape)  # Skip the label; the box stays selected

        user.key(Qt.Key.Key_V)

        assert user.window.action("tool_select").isChecked()
        assert len(user.window.session.selection) == 0

    def test_escape_finishes_text_without_losing_it(self, user: User) -> None:
        """UX-TL-05: Esc while typing commits the text."""
        user.key(Qt.Key.Key_T)
        user.click((60, 150))
        user.type_text("Look")
        user.snap("typing")

        user.key(Qt.Key.Key_Escape)

        notes = [
            a
            for a in user.window.session.document.annotations
            if a.kind.value == "text"
        ]
        assert [n.text for n in notes] == ["Look"]  # ty: ignore[missing-attribute]  # filtered to TextNote


class TestUndo:
    """Every change is undoable."""

    def test_draw_move_resize_nudge_delete_all_undo(self, user: User) -> None:
        """Each gesture is one undo step and undo restores the original.

        UX-G-03, UX-SEL-03..06.
        """
        original = user.window.flattened()
        user.key(Qt.Key.Key_R)
        user.drag((50, 100), (150, 180))
        user.key(Qt.Key.Key_Escape)  # Skip the label
        user.key(Qt.Key.Key_V)
        user.key(Qt.Key.Key_Escape)  # Deselect, so the drag moves rather than resizes
        user.drag((100, 100), (130, 120))
        user.drag((180, 200), (220, 240))
        for _ in range(3):
            user.key(Qt.Key.Key_Right)
        user.snap("edited")
        user.key(Qt.Key.Key_Delete)
        history = user.window.session.history

        steps = 0
        while history.can_undo:
            user.shortcut("Ctrl+Z")
            steps += 1

        assert steps == 5  # draw, move, resize, nudge x3 (one step), delete
        assert user.window.flattened() == original
        for _ in range(steps):
            user.shortcut("Ctrl+Y")
        assert user.window.session.document.annotations == ()

    def test_undo_menu_names_the_change(self, user: User) -> None:
        """UX-G-03: the Undo action says what it will undo."""
        user.key(Qt.Key.Key_E)

        user.drag((10, 10), (60, 60))

        assert user.window.action("undo").text().replace("&", "") == "Undo Draw ellipse"


class TestCrop:
    """Crop is non-destructive."""

    def test_crop_then_undo_restores_everything(self, user: User) -> None:
        """Enter applies the crop; undo restores image and annotation positions.

        UX-TL-11.
        """
        user.key(Qt.Key.Key_A)
        user.drag((60, 200), (200, 150))
        before = user.window.flattened()
        user.key(Qt.Key.Key_C)
        user.drag((50, 50), (350, 250))
        user.snap("crop frame")

        user.key(Qt.Key.Key_Return)

        cropped = user.window.flattened()
        assert (cropped.width(), cropped.height()) == (300, 200)
        assert "300 × 200" in user.status_text()  # noqa: RUF001
        assert user.window.action("tool_select").isChecked()
        user.snap("cropped")
        user.shortcut("Ctrl+Z")
        assert user.window.flattened() == before

    def test_escape_cancels_crop_frame(self, user: User) -> None:
        """UX-TL-11: Esc discards the frame and keeps the image."""
        user.key(Qt.Key.Key_C)
        user.drag((50, 50), (150, 150))

        user.key(Qt.Key.Key_Escape)
        user.key(Qt.Key.Key_Return)

        assert user.window.flattened().size().width() == 400

    def test_crop_frame_is_clamped_to_image(self, user: User) -> None:
        """UX-TL-11: dragging past the edge crops at the edge, never enlarges."""
        user.key(Qt.Key.Key_C)
        user.drag((200, 150), (900, 900))

        user.key(Qt.Key.Key_Return)

        cropped = user.window.flattened()
        assert (cropped.width(), cropped.height()) == (200, 150)


class TestBrushHighlight:
    """Highlighting by hand keeps what is beneath readable."""

    def test_brush_over_the_image_then_move_the_stroke(self, user: User) -> None:
        """B and a drag tint white yellow and keep black black; the stroke moves.

        UX-TL-18.
        """
        user.key(Qt.Key.Key_B)
        user.drag((240, 225), (380, 225))  # Across the black square
        user.snap("brush highlight")

        marked = user.window.flattened()
        tint = Pixels.at(marked, 270, 225)
        assert tint.red() == 255
        assert tint.blue() < 200
        assert Pixels.at(marked, 325, 225) == QColor("black")
        assert Pixels.is_white(Pixels.at(marked, 270, 245))

        user.key(Qt.Key.Key_V)
        user.drag((270, 225), (270, 125))

        moved = user.window.flattened()
        assert Pixels.is_white(Pixels.at(moved, 270, 225))
        assert Pixels.at(moved, 270, 125) == tint


class TestObfuscate:
    """Obfuscation always hides what is beneath it."""

    def test_moved_and_cropped_obfuscation_still_pixelates(self, user: User) -> None:
        """After moving and cropping, exported pixels beneath stay block-averaged.

        UX-TL-09.
        """
        user.key(Qt.Key.Key_O)
        user.drag((30, 30), (110, 70))
        user.key(Qt.Key.Key_V)
        user.drag((60, 50), (300, 210))  # Move it over the black square
        user.key(Qt.Key.Key_C)
        user.drag((250, 150), (399, 299))
        user.key(Qt.Key.Key_Return)
        user.snap("obfuscated after move and crop")

        exported = user.window.flattened()

        # The square's black/white edge (image x=300 → export x=50) falls inside one
        # pixelation block, so both sides of it now share one blended gray value.
        left = Pixels.at(exported, 49, 70)
        right = Pixels.at(exported, 50, 70)
        assert left == right, "the original sharp edge is still visible"
        assert 0 < left.lightness() < 255


class TestEscapeFromControls:
    """Esc still leads to rest when a control, not the image, has the keyboard."""

    @pytest.mark.parametrize("control", [QSpinBox, QFontComboBox])
    def test_second_escape_after_a_style_field_selects(
        self, user: User, control: type[QWidget]
    ) -> None:
        """UX-SEL-09: Esc leaves the field, then the tool and the selection."""
        user.key(Qt.Key.Key_N)
        user.click((60, 60))
        field = next(w for w in user.window.findChildren(control) if w.isVisible())
        field.setFocus()

        user.key(Qt.Key.Key_Escape)
        after_first = (
            user.window.canvas.hasFocus(),
            user.window.action("tool_counter").isChecked(),
            len(user.window.session.selection),
        )
        user.key(Qt.Key.Key_Escape)

        assert after_first == (True, True, 1)
        assert user.window.action("tool_select").isChecked()
        assert len(user.window.session.selection) == 0

    def test_one_escape_after_clicking_a_tab_selects(self, user: User) -> None:
        """UX-SEL-09: a clicked tab keeps the keyboard, but there is nothing to undo."""
        user.key(Qt.Key.Key_A)
        tab = user.window.tab_bar.tabRect(0).center()
        QTest.mouseClick(user.window.tab_bar, Qt.MouseButton.LeftButton, NO_MODS, tab)
        user.window.tab_bar.setFocus()

        user.key(Qt.Key.Key_Escape)

        assert user.window.action("tool_select").isChecked()
        assert user.window.canvas.hasFocus()

    def test_other_keys_are_left_alone(self, user: User) -> None:
        """Only Esc returns the keyboard to the image."""
        user.key(Qt.Key.Key_A)
        user.window.tab_bar.setFocus()

        user.key(Qt.Key.Key_F12)

        assert user.window.tab_bar.hasFocus()
        assert user.window.action("tool_arrow").isChecked()

    def test_escape_in_an_empty_window_does_nothing(self, user: User) -> None:
        """UX-TAB-07: with no image there is no tool to leave."""
        user.window.set_keep_open_when_empty(keep=True)
        user.window.session.history.mark_delivered()
        user.window.close_tab()

        QTest.keyClick(user.window, Qt.Key.Key_Escape)

        assert user.window.isVisible()


class TestTextAndCounters:
    """Text and numbered markers."""

    def test_backspace_edits_text_and_empty_text_is_removed(self, user: User) -> None:
        """Backspace deletes characters; clearing the text deletes the note.

        UX-TL-05.
        """
        user.key(Qt.Key.Key_T)
        user.click((60, 150))
        user.type_text("Hix")
        user.key(Qt.Key.Key_Backspace)
        user.key(Qt.Key.Key_Escape)
        notes = user.window.session.document.annotations
        assert notes[0].text == "Hi"  # ty: ignore[missing-attribute]  # only a TextNote exists

        user.key(Qt.Key.Key_V)
        user.double_click((70, 160))
        editor = QApplication.focusWidget()
        assert isinstance(editor, QPlainTextEdit)
        editor.selectAll()
        user.key(Qt.Key.Key_Delete)
        user.key(Qt.Key.Key_Escape)

        assert user.window.session.document.annotations == ()

    def test_font_size_resizes_the_selected_counter(self, user: User) -> None:
        """UX-TL-17: the number and its circle grow and shrink with the font size."""
        user.key(Qt.Key.Key_N)
        user.click((150, 150))
        size = next(
            s for s in user.window.findChildren(QSpinBox) if s.toolTip() == "Font size"
        )
        start = size.value()
        before = user.window.flattened()
        probe = 150 + round(start * 1.5)  # Outside the circle until it doubles
        assert Pixels.is_white(Pixels.at(before, probe, 150))

        size.setValue(start * 2)
        larger = user.window.flattened()
        size.setValue(start)

        assert Pixels.is_reddish(Pixels.at(larger, probe, 150))
        assert user.window.flattened() == before
        assert len(user.window.session.selection) == 1

    def test_dragging_a_counter_changes_its_font_size(self, user: User) -> None:
        """UX-TL-17: the size shown is the counter's real size, however set."""
        user.key(Qt.Key.Key_N)
        user.click((150, 150))
        size = next(
            s for s in user.window.findChildren(QSpinBox) if s.toolTip() == "Font size"
        )
        start = size.value()
        user.key(Qt.Key.Key_V)
        user.click((150, 150))
        before = user.window.flattened()

        user.drag((150 + start, 150 + start), (190, 190))
        dragged, shown = user.window.flattened(), size.value()
        size.setValue(start)
        restored = user.window.flattened()
        size.setValue(40)

        assert shown == 40
        assert restored == before
        assert user.window.flattened() == dragged
        user.shortcut("Ctrl+Z")
        user.shortcut("Ctrl+Z")
        user.shortcut("Ctrl+Z")
        assert size.value() == start

    def test_counters_number_themselves_and_restart_after_text_label(
        self, user: User
    ) -> None:
        """UX-TL-06, UX-TL-07: 1, 2, 3; relabel 3 to "A"; the next counter is 1."""
        user.key(Qt.Key.Key_N)
        for x in (60, 120, 180):
            user.click((x, 150))
        user.key(Qt.Key.Key_Escape)
        user.key(Qt.Key.Key_Escape)

        user.double_click((180, 150))
        user.type_text("A")
        user.key(Qt.Key.Key_Return)
        user.key(Qt.Key.Key_N)
        user.click((240, 150))
        user.snap("counters")

        labels = [a.label for a in user.window.session.document.annotations]  # ty: ignore[missing-attribute]  # all counters
        assert labels == ["1", "2", "A", "1"]


class TestSelection:
    """Selecting, moving, resizing, and styling."""

    def test_rubber_band_selects_and_moves_together(self, user: User) -> None:
        """UX-SEL-02, UX-SEL-03: box-select two shapes and drag them as one."""
        user.key(Qt.Key.Key_R)
        user.drag((20, 120), (60, 160))
        user.drag((80, 120), (120, 160))
        user.key(Qt.Key.Key_Escape)  # Skip the label
        user.key(Qt.Key.Key_V)
        user.drag((5, 105), (130, 170))
        assert len(user.window.session.selection) == 2

        user.drag((40, 120), (40, 220))

        exported = user.window.flattened()
        assert Pixels.is_reddish(Pixels.at(exported, 20, 240))
        assert Pixels.is_reddish(Pixels.at(exported, 80, 240))
        assert Pixels.is_white(Pixels.at(exported, 20, 140))

    def test_ctrl_a_then_delete_clears_everything(self, user: User) -> None:
        """UX-SEL-02, UX-SEL-06: Ctrl+A selects all, Delete removes all."""
        user.key(Qt.Key.Key_L)
        user.drag((10, 10), (100, 10))
        user.drag((10, 30), (100, 30))

        user.shortcut("Ctrl+A")
        user.key(Qt.Key.Key_Delete)

        assert user.window.session.document.annotations == ()

    def test_layer_shortcuts_restack_the_selection(self, user: User) -> None:
        """UX-SEL-10: Ctrl+]/[ step the selection; with Shift it jumps to an end."""
        user.key(Qt.Key.Key_L)
        for y in (10, 30, 50, 70):
            user.drag((10, y), (100, y))
        session = user.window.session
        a, b, c, d = (item.id for item in session.document.annotations)
        session.selection.set([b])

        def order() -> list[str]:
            return [item.id for item in session.document.annotations]

        steps = [
            ("Ctrl+]", [a, c, b, d]),
            ("Ctrl+Shift+]", [a, c, d, b]),
            ("Ctrl+[", [a, c, b, d]),
            ("Ctrl+Shift+[", [b, a, c, d]),
        ]
        for sequence, expected in steps:
            user.shortcut(sequence)
            assert order() == expected, sequence

        assert user.window.action("undo").text() == "&Undo Send to back"
        user.shortcut("Ctrl+Z")
        assert order() == [a, c, b, d]

    def test_style_change_applies_to_selection_and_becomes_default(
        self, user: User
    ) -> None:
        """Changing width restyles the selection in one undo step and sets the default.

        UX-SEL-07.
        """
        user.key(Qt.Key.Key_R)
        user.drag((50, 100), (150, 180))
        spin = next(
            box
            for box in user.window.findChildren(QSpinBox)
            if box.toolTip() == "Line width in pixels"
        )

        spin.setValue(9)

        rect = user.window.session.document.annotations[0]
        assert rect.style.width == 9
        assert user.window.action("undo").text().replace("&", "") == "Undo Change style"
        user.drag((200, 100), (300, 180))
        assert user.window.session.document.annotations[1].style.width == 9

    def test_shift_constrains_rectangle_to_square(self, user: User) -> None:
        """UX-TL-02: Shift-drag draws a square."""
        user.key(Qt.Key.Key_R)

        user.drag((20, 20), (120, 70), SHIFT)

        bounds = user.window.session.document.annotations[0].bounds
        assert round(bounds.width) == round(bounds.height)


class TestCopyPaste:
    """Element copy and paste."""

    def test_paste_into_another_editor_offsets_copy(
        self, open_editor: Callable[[QImage], User], sample_image: QImage
    ) -> None:
        """Ctrl+C in one editor, Ctrl+V in another → offset copy, selected.

        UX-SEL-08.
        """
        first = open_editor(sample_image)
        first.key(Qt.Key.Key_E)
        first.drag((20, 20), (80, 80))
        first.key(Qt.Key.Key_Escape)  # Skip the label
        first.shortcut("Ctrl+C")
        second = open_editor(sample_image)

        second.shortcut("Ctrl+V")

        pasted = second.window.session.document.annotations
        assert len(pasted) == 1
        assert pasted[0].bounds.x == pytest.approx(
            first.window.session.document.annotations[0].bounds.x + 10
        )
        assert len(second.window.session.selection) == 1


class TestNavigation:
    """Zoom and scroll."""

    def test_ctrl_wheel_keeps_point_under_cursor(
        self, open_editor: Callable[[QImage], User]
    ) -> None:
        """Zooming with Ctrl+wheel keeps the image point under the cursor fixed.

        UX-NAV-01.
        """
        large = QImage(3000, 2000, QImage.Format.Format_RGB32)
        large.fill(Qt.GlobalColor.white)
        user = open_editor(large)
        user.shortcut("Ctrl+0")
        canvas = user.window.canvas
        anchor = user.view_point(1500, 900)
        before = canvas.to_image(QPointF(anchor))

        for _ in range(3):
            event = QWheelEvent(
                QPointF(anchor),
                QPointF(canvas.mapToGlobal(anchor)),
                QPoint(0, 0),
                QPoint(0, 120),
                Qt.MouseButton.NoButton,
                CTRL,
                Qt.ScrollPhase.NoScrollPhase,
                False,  # noqa: FBT003 — Qt's positional 'inverted'
            )
            QApplication.sendEvent(canvas.viewport(), event)

        after = canvas.to_image(QPointF(anchor))
        assert canvas.zoom > 1.9
        assert after.distance_to(before) < 1.5

    def test_zoom_shortcuts_and_status(self, user: User) -> None:
        """Ctrl+= zooms in, Ctrl+0 resets, status shows size and zoom.

        UX-NAV-02, UX-NAV-05.
        """
        user.shortcut("Ctrl+=")
        assert user.window.canvas.zoom > 1.0

        user.shortcut("Ctrl+0")

        assert user.window.canvas.zoom == 1.0
        assert "100%" in user.status_text()
        assert "400 × 300" in user.status_text()  # noqa: RUF001


class TestDiscoverability:
    """Every action is discoverable."""

    @pytest.mark.parametrize(
        ("key", "tool"),
        [
            (Qt.Key.Key_V, "select"),
            (Qt.Key.Key_C, "crop"),
            (Qt.Key.Key_R, "rectangle"),
            (Qt.Key.Key_E, "ellipse"),
            (Qt.Key.Key_L, "line"),
            (Qt.Key.Key_A, "arrow"),
            (Qt.Key.Key_T, "text"),
            (Qt.Key.Key_N, "counter"),
            (Qt.Key.Key_H, "highlight"),
            (Qt.Key.Key_B, "brush_highlight"),
            (Qt.Key.Key_O, "obfuscate"),
            (Qt.Key.Key_F, "freehand"),
            (Qt.Key.Key_S, "emoji"),
        ],
    )
    def test_tool_shortcut_activates_tool(
        self, user: User, key: Qt.Key, tool: str
    ) -> None:
        """Each single-letter shortcut activates its tool and the toolbar shows it.

        UX-TL-01.
        """
        user.key(key)

        assert user.window.action(f"tool_{tool}").isChecked()

    def test_every_action_shows_its_shortcut(self, user: User) -> None:
        """UX-G-02: tooltips name the shortcut for every action that has one."""
        names = [
            "save",
            "save_as",
            "copy_image",
            "print",
            "undo",
            "redo",
            "zoom_fit",
            "tool_arrow",
        ]

        tips = {n: user.window.action(n).toolTip() for n in names}

        assert all("(" in tip and ")" in tip for tip in tips.values()), tips


class TestSaving:
    """Saving and closing."""

    def test_ctrl_s_saves_with_pattern_then_overwrites(
        self, user: User, tmp_path: Path
    ) -> None:
        """UX-OUT-02: first Ctrl+S picks a name; the second overwrites the same file."""
        user.shortcut("Ctrl+S")
        saved = sorted((tmp_path / "out").glob("*.png"))
        assert len(saved) == 1
        assert saved[0].name in user.window.windowTitle()

        user.key(Qt.Key.Key_R)
        user.drag((10, 10), (90, 90))
        user.shortcut("Ctrl+S")

        assert sorted((tmp_path / "out").glob("*.png")) == saved
        assert Pixels.is_reddish(QImage(str(saved[0])).pixelColor(10, 50))

    def test_save_failure_is_reported_and_work_kept(
        self,
        open_editor: Callable[[QImage], User],
        sample_image: QImage,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failed save shows a message and the editor stays open with its work.

        UX-OUT-04.
        """
        blocker = tmp_path / "out"
        blocker.write_text("not a folder", encoding="utf-8")
        shown: list[str] = []
        monkeypatch.setattr(
            QMessageBox, "warning", lambda *args: shown.append(str(args[2]))
        )
        current = open_editor(sample_image)
        current.key(Qt.Key.Key_R)
        current.drag((10, 10), (90, 90))

        current.shortcut("Ctrl+S")

        assert shown
        assert "folder" in shown[0].lower()
        assert current.window.isVisible()
        assert not current.window.session.history.is_delivered

    def test_close_with_undelivered_changes_asks(
        self, user: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-G-06: Cancel keeps the editor open; after copying, closing doesn't ask."""
        asked: list[str] = []

        def cancel(prompt: ClosePrompt, _parent: object) -> CloseChoice:
            asked.append(prompt.message)
            return CloseChoice.CANCEL

        monkeypatch.setattr(ClosePrompt, "ask", cancel)
        user.key(Qt.Key.Key_R)
        user.drag((10, 10), (90, 90))

        user.window.close()
        assert asked
        assert user.window.isVisible()

        user.shortcut("Ctrl+Shift+C")
        user.window.close()
        assert len(asked) == 1
        assert not user.window.isVisible()


class TestPanning:
    """Moving around a large image."""

    @pytest.fixture
    def large_user(self, open_editor: Callable[[QImage], User]) -> User:
        """An editor at 100% on an image larger than the window."""
        large = QImage(3000, 2000, QImage.Format.Format_RGB32)
        large.fill(Qt.GlobalColor.white)
        user = open_editor(large)
        user.shortcut("Ctrl+0")
        return user

    def test_space_drag_pans(self, large_user: User) -> None:
        """UX-NAV-04: hold Space and drag to pan; nothing is drawn."""
        canvas = large_user.window.canvas
        viewport = canvas.viewport()
        before = canvas.horizontalScrollBar().value()
        start = QPoint(400, 300)
        QTest.keyPress(canvas, Qt.Key.Key_Space)

        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, NO_MODS, start)
        QTest.mouseMove(viewport, start - QPoint(100, 0))
        QTest.mouseRelease(
            viewport, Qt.MouseButton.LeftButton, NO_MODS, start - QPoint(100, 0)
        )
        QTest.keyRelease(canvas, Qt.Key.Key_Space)

        assert canvas.horizontalScrollBar().value() == before + 100
        assert large_user.window.session.document.annotations == ()

    def test_middle_drag_pans(self, large_user: User) -> None:
        """UX-NAV-04: middle-button drag pans."""
        canvas = large_user.window.canvas
        viewport = canvas.viewport()
        before = canvas.verticalScrollBar().value()
        start = large_user.view_point(1500, 1000)

        QTest.mousePress(
            viewport, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, start
        )
        QTest.mouseMove(viewport, start - QPoint(0, 80))
        QTest.mouseRelease(
            viewport,
            Qt.MouseButton.MiddleButton,
            Qt.KeyboardModifier.NoModifier,
            start - QPoint(0, 80),
        )

        assert canvas.verticalScrollBar().value() == before + 80

    def test_shift_wheel_scrolls_horizontally(self, large_user: User) -> None:
        """UX-NAV-03: Shift+wheel scrolls sideways."""
        canvas = large_user.window.canvas
        before = canvas.horizontalScrollBar().value()
        pos = QPointF(large_user.view_point(1500, 1000))
        event = QWheelEvent(
            pos,
            pos,
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            SHIFT,
            Qt.ScrollPhase.NoScrollPhase,
            False,  # noqa: FBT003 — Qt's positional 'inverted'
        )

        QApplication.sendEvent(canvas.viewport(), event)

        assert canvas.horizontalScrollBar().value() == before + 120

    def test_status_shows_pointer_position(self, large_user: User) -> None:
        """UX-NAV-05: the status bar shows the pointer position in image pixels."""
        viewport = large_user.window.canvas.viewport()
        spot = QPoint(300, 200)
        expected = large_user.window.canvas.to_image(QPointF(spot))
        # Start elsewhere: Qt sends no move event if an earlier test left the
        # pointer on ``spot`` already
        QTest.mouseMove(viewport, spot + QPoint(40, 40))

        QTest.mouseMove(viewport, spot)

        assert f"{int(expected.x)}, {int(expected.y)}" in large_user.status_text()


class TestDropToOpen:
    """Opening images by dropping files."""

    def test_dropping_an_image_requests_an_editor(
        self, user: User, tmp_path: Path, qtbot: QtBot
    ) -> None:
        """UX-OUT-06: dropping image files on the editor asks to open each one."""
        picture = tmp_path / "dropped.png"
        QImage(10, 10, QImage.Format.Format_RGB32).save(str(picture))
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(picture))])
        point = QPointF(100, 100)
        enter = QDragEnterEvent(
            point.toPoint(),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        drop = QDropEvent(
            point,
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )

        QApplication.sendEvent(user.window, enter)
        with qtbot.waitSignal(user.window.open_image_requested) as signal:
            QApplication.sendEvent(user.window, drop)

        assert enter.isAccepted()
        assert signal.args[0] == picture


class TestStableChrome:
    """The window layout does not jump around."""

    def test_switching_tools_and_selecting_never_moves_canvas(self, user: User) -> None:
        """UX-G-07: the canvas stays put across every tool and selection change."""
        canvas = user.window.canvas
        positions = set()
        user.key(Qt.Key.Key_R)
        user.drag((20, 20), (120, 120))
        for key in (
            Qt.Key.Key_V,
            Qt.Key.Key_C,
            Qt.Key.Key_R,
            Qt.Key.Key_E,
            Qt.Key.Key_L,
            Qt.Key.Key_A,
            Qt.Key.Key_T,
            Qt.Key.Key_N,
            Qt.Key.Key_H,
            Qt.Key.Key_O,
            Qt.Key.Key_F,
            Qt.Key.Key_V,
        ):
            user.key(key)
            QApplication.processEvents()
            positions.add(canvas.mapTo(user.window, QPoint(0, 0)).y())
        user.click((70, 20))
        QApplication.processEvents()
        positions.add(canvas.mapTo(user.window, QPoint(0, 0)).y())

        assert len(positions) == 1, positions


class TestBoxLabels:
    """Typing text into rectangles and ellipses."""

    def test_double_click_inside_hollow_rectangle_types_a_label(
        self, user: User
    ) -> None:
        """UX-TL-13: double-click inside a hollow rectangle, type a centered label."""
        user.key(Qt.Key.Key_R)
        user.drag((100, 100), (300, 200))
        before = user.window.flattened()

        user.double_click((200, 150))
        user.type_text("Login")
        user.snap("typing a label")
        user.key(Qt.Key.Key_Escape)
        user.snap("label committed")

        box = user.window.session.document.annotations[0]
        assert getattr(box, "text", None) == "Login"
        after = user.window.flattened()
        center_changed = any(
            after.pixelColor(x, y) != before.pixelColor(x, y)
            for x in range(170, 231)
            for y in range(140, 161)
        )
        assert center_changed, "label text should be drawn near the box center"
        assert user.window.action("undo").text().replace("&", "") == "Undo Edit label"

    def test_enter_on_selected_box_edits_and_clearing_removes_label(
        self, user: User
    ) -> None:
        """UX-TL-13, UX-OUT-07: Enter edits the selected box label; empty clears it."""
        user.key(Qt.Key.Key_E)
        user.drag((100, 100), (300, 220))
        user.key(Qt.Key.Key_Return)
        user.type_text("Two words")
        user.key(Qt.Key.Key_Escape)
        assert user.window.isVisible(), "Enter must edit, not copy-and-close"

        user.key(Qt.Key.Key_F2)
        editor = QApplication.focusWidget()
        assert editor is not None
        user.shortcut("Ctrl+A")
        user.key(Qt.Key.Key_Delete)
        user.key(Qt.Key.Key_Escape)

        assert getattr(user.window.session.document.annotations[0], "text", None) == ""

    def test_label_wraps_inside_the_box(self, user: User) -> None:
        """UX-TL-13: long labels wrap to the box width instead of overflowing it."""
        user.key(Qt.Key.Key_R)
        user.drag((150, 100), (250, 220))
        user.double_click((200, 160))
        user.type_text("a long label that must wrap")
        user.key(Qt.Key.Key_Escape)

        exported = user.window.flattened()

        outside = [exported.pixelColor(x, 160) for x in (120, 140, 260, 280)]
        assert all(Pixels.is_white(c) for c in outside)


class TestChangingTool:
    """Changing the tool deselects, so the style bar is the new tool's."""

    @staticmethod
    def _shown_fields(user: User) -> set[str]:
        """Return the tooltips of the style bar's visible controls."""
        bar = user.window.findChild(StyleBar)
        assert bar is not None
        return {
            w.toolTip()
            for w in bar.findChildren(QWidget)
            if w.toolTip() and w.isVisibleTo(bar)
        }

    def test_changing_tool_shows_the_new_tools_options(self, user: User) -> None:
        """UX-SEL-12: with text selected, O shows Obfuscate's options at once."""
        user.key(Qt.Key.Key_O)
        expected = self._shown_fields(user)
        user.key(Qt.Key.Key_T)
        user.click((60, 150))
        user.type_text("Hi")
        user.key(Qt.Key.Key_Escape)
        assert len(user.window.session.selection) == 1
        assert self._shown_fields(user) != expected

        user.key(Qt.Key.Key_O)

        assert len(user.window.session.selection) == 0
        assert self._shown_fields(user) == expected

    def test_toolbar_click_while_typing_keeps_text_and_deselects(
        self, user: User
    ) -> None:
        """UX-SEL-12: picking a tool mid-typing commits the text, then deselects."""
        user.key(Qt.Key.Key_T)
        user.click((60, 150))
        user.type_text("Hi")

        user.window.action("tool_arrow").trigger()

        assert not user.window.canvas.editors.is_open
        assert len(user.window.session.document.annotations) == 1
        assert len(user.window.session.selection) == 0

    def test_choosing_the_active_tool_keeps_the_selection(self, user: User) -> None:
        """Pressing the active tool's key again changes nothing."""
        user.key(Qt.Key.Key_A)
        user.drag((100, 250), (250, 120))

        user.key(Qt.Key.Key_A)

        assert len(user.window.session.selection) == 1


class TestLabelFirstBoxes:
    """Drawing a box goes straight to typing its label."""

    def test_new_box_shows_no_hint(self, user: User) -> None:
        """UX-TL-13: the open label editor is empty, without a placeholder."""
        user.key(Qt.Key.Key_R)
        user.drag((100, 100), (300, 200))

        editor = user.window.canvas.editors.widget

        assert isinstance(editor, QTextEdit)
        assert editor.placeholderText() == ""

    def test_draw_then_type_labels_the_new_box(self, user: User) -> None:
        """UX-TL-13: after drawing a rectangle, typing goes straight into it."""
        user.key(Qt.Key.Key_R)
        user.drag((100, 100), (300, 200))

        user.type_text("Step 1")
        user.key(Qt.Key.Key_Escape)

        assert getattr(user.window.session.document.annotations[0], "text", None) == (
            "Step 1"
        )

    def test_undo_right_after_drawing_removes_the_box(self, user: User) -> None:
        """UX-G-03: Ctrl+Z with the empty label editor open undoes the box itself."""
        user.key(Qt.Key.Key_R)
        user.drag((100, 100), (300, 200))

        user.shortcut("Ctrl+Z")

        assert user.window.session.document.annotations == ()
        assert not user.window.canvas.editors.is_open

    def test_undo_while_typing_edits_text_first(self, user: User) -> None:
        """Ctrl+Z while typing a label undoes typing, not the box."""
        user.key(Qt.Key.Key_R)
        user.drag((100, 100), (300, 200))
        user.type_text("abc")

        user.shortcut("Ctrl+Z")

        assert len(user.window.session.document.annotations) == 1
        assert user.window.canvas.editors.is_open


@pytest.mark.usefixtures("real_close_prompt")
class TestClosePromptKeyboard:
    """UX-G-06: the real prompt answered from the keyboard, end to end."""

    @pytest.fixture
    def real_close_prompt(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Let the real dialog run instead of the suite-wide automatic answer."""
        monkeypatch.setattr(ClosePrompt, "ask", REAL_ASK)

    def _edit_then_close(self, user: User, key: Qt.Key) -> None:
        """Draw a box, press Ctrl+W, and answer the prompt with ``key``."""
        user.key(Qt.Key.Key_R)
        user.drag((10, 10), (90, 90))
        user.key(Qt.Key.Key_Escape)  # Skip the label
        answer_when_open(lambda box: QTest.keyClick(box, key))
        user.shortcut("Ctrl+W")

    def test_n_closes_without_saving(
        self, user: User, output_settings: OutputSettings, qtbot: QtBot
    ) -> None:
        """Ctrl+W then N: the editor closes and nothing is written."""
        self._edit_then_close(user, Qt.Key.Key_N)

        qtbot.waitUntil(lambda: not user.window.isVisible())
        assert not any(output_settings.directory.glob("*"))

    def test_s_saves_then_closes(
        self, user: User, output_settings: OutputSettings, qtbot: QtBot
    ) -> None:
        """Ctrl+W then S: the image is saved to the output folder and closes."""
        self._edit_then_close(user, Qt.Key.Key_S)

        qtbot.waitUntil(lambda: not user.window.isVisible())
        saved = list(output_settings.directory.glob("*.png"))
        assert len(saved) == 1
        assert Pixels.is_reddish(QImage(str(saved[0])).pixelColor(10, 50))

    def test_esc_keeps_working(self, user: User) -> None:
        """Ctrl+W then Esc: the editor and its edits stay."""
        self._edit_then_close(user, Qt.Key.Key_Escape)

        assert user.window.isVisible()
        assert len(user.window.session.document.annotations) == 1
        # Teardown closes the editor; don't let the real prompt block it
        user.window.session.history.mark_delivered()


BLUE = Color(0, 0, 255)


class TestTextBoxes:
    """Text boxes: auto-fit or fixed size, outline, alignment, and shadow."""

    @staticmethod
    def _style_action(user: User, tip: str) -> QAction:
        """Return the style-bar toggle with tooltip ``tip``."""
        return next(a for a in user.window.findChildren(QAction) if a.toolTip() == tip)

    @staticmethod
    def _offers(user: User, tip: str) -> bool:
        """Return True if the style bar shows the button with tooltip ``tip``."""
        user.window.resize(1300, 700)  # Room for every option
        QApplication.processEvents()
        buttons = user.window.findChildren(QToolButton)
        return next(b for b in buttons if b.toolTip() == tip).isVisible()

    def test_click_fits_text_and_drag_keeps_the_box(self, user: User) -> None:
        """A click makes a box that fits; a drag makes a box of the dragged size."""
        user.key(Qt.Key.Key_T)
        user.click((40, 40))
        user.type_text("Fit")
        user.key(Qt.Key.Key_Escape)
        user.drag((150, 100), (330, 220))
        user.type_text("Fixed")
        user.snap("typing-fixed")
        user.key(Qt.Key.Key_Escape)

        fitted, fixed = user.window.session.document.annotations
        assert isinstance(fitted, TextNote)
        assert isinstance(fixed, TextNote)
        assert fitted.auto_fit
        assert fitted.rect.width < 100
        assert not fixed.auto_fit
        assert (fixed.rect.width, fixed.rect.height) == pytest.approx((180, 120), abs=1)
        assert fixed.text == "Fixed"
        assert fitted.style.fill == WHITE
        assert Pixels.is_white(Pixels.at(user.window.flattened(), 320, 210))

    def test_drawn_box_has_no_hint_and_survives_esc_when_empty(
        self, user: User
    ) -> None:
        """UX-TL-14: Esc without typing keeps a dragged box; a clicked one vanishes."""
        user.key(Qt.Key.Key_T)
        user.click((40, 40))
        user.key(Qt.Key.Key_Escape)
        user.drag((150, 100), (330, 220))
        editor = QApplication.focusWidget()
        assert isinstance(editor, QTextEdit)
        assert editor.placeholderText() == ""

        user.key(Qt.Key.Key_Escape)

        (box,) = user.window.session.document.annotations
        assert isinstance(box, TextNote)
        assert box.text == ""
        assert (box.rect.width, box.rect.height) == pytest.approx((180, 120), abs=1)
        assert user.window.session.selection.ids == (box.id,)

    def test_clearing_a_fixed_box_keeps_it(self, user: User) -> None:
        """UX-TL-14: deleting all text in a dragged box leaves the empty box."""
        user.key(Qt.Key.Key_T)
        user.drag((150, 100), (330, 220))
        user.type_text("Gone")
        user.key(Qt.Key.Key_Escape)
        user.click((200, 150))  # The Text tool edits text it is clicked on
        editor = QApplication.focusWidget()
        assert isinstance(editor, QTextEdit)
        editor.selectAll()
        user.key(Qt.Key.Key_Delete)
        user.key(Qt.Key.Key_Escape)

        (box,) = user.window.session.document.annotations
        assert isinstance(box, TextNote)
        assert box.text == ""

    def test_text_starts_on_the_image(self, user: User) -> None:
        """UX-TL-05, UX-TL-14: text placed in the margin is clamped to the image."""
        user.key(Qt.Key.Key_T)
        user.drag((300, 200), (480, 360))
        user.type_text("Edge")
        user.key(Qt.Key.Key_Escape)
        user.click((-40, -30))
        user.type_text("Corner")
        user.key(Qt.Key.Key_Escape)

        dragged, clicked = user.window.session.document.annotations
        assert isinstance(dragged, TextNote)
        assert isinstance(clicked, TextNote)
        assert dragged.rect == Rect(300, 200, 100, 100)
        assert clicked.rect.top_left == Point(0, 0)

    def test_alignment_shows_only_for_fixed_boxes_and_auto_fit_restores(
        self, user: User
    ) -> None:
        """Fixed boxes offer alignment; Auto-fit shrinks the box back to its text."""
        user.window.resize(1200, 700)  # Wide enough to hide nothing
        user.key(Qt.Key.Key_T)
        user.click((40, 40))
        user.type_text("Hello")
        user.key(Qt.Key.Key_Escape)
        center = self._style_action(user, "Center horizontally")
        auto_fit = self._style_action(user, "Size the box to its text")
        assert self._offers(user, "Size the box to its text")
        assert auto_fit.isChecked()
        assert not self._offers(user, "Center horizontally")

        auto_fit.trigger()
        assert self._offers(user, "Center horizontally")
        center.trigger()
        self._style_action(user, "Align bottom").trigger()
        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert not note.auto_fit
        assert (note.style.h_align, note.style.v_align) == (
            HAlign.CENTER,
            VAlign.BOTTOM,
        )

        auto_fit.trigger()
        refit = user.window.session.document.annotations[0]
        assert isinstance(refit, TextNote)
        assert refit.auto_fit
        assert not self._offers(user, "Center horizontally")
        assert user.window.action("undo").text().replace("&", "") == (
            "Undo Auto-fit text"
        )

    def test_resizing_a_box_fixes_its_size(self, user: User) -> None:
        """Dragging a handle of selected text resizes it and turns off auto-fit."""
        user.key(Qt.Key.Key_T)
        user.click((40, 40))
        user.type_text("Grow")
        user.key(Qt.Key.Key_Escape)
        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        corner = note.rect.bottom_right

        user.drag((corner.x, corner.y), (corner.x + 120, corner.y + 60))

        resized = user.window.session.document.annotations[0]
        assert isinstance(resized, TextNote)
        assert not resized.auto_fit
        assert resized.rect.width == pytest.approx(note.rect.width + 120, abs=1)

    def test_outline_and_shadow_restyle_and_refit(self, user: User) -> None:
        """An outline widens the auto-fit box; shadow toggles for text and boxes."""
        user.key(Qt.Key.Key_T)
        user.click((40, 40))
        user.type_text("Edge")
        user.key(Qt.Key.Key_Escape)
        before = user.window.session.document.annotations[0]
        assert isinstance(before, TextNote)

        user.window.session.restyle_selected(
            lambda s: replace(s, outline=BLACK, width=10), Renderer.fit
        )
        self._style_action(user, "Drop shadow").trigger()

        after = user.window.session.document.annotations[0]
        assert isinstance(after, TextNote)
        assert after.style.shadow
        assert after.rect.width == pytest.approx(before.rect.width + 10)
        user.key(Qt.Key.Key_Escape)  # Rest: Select, nothing selected
        user.key(Qt.Key.Key_R)
        assert self._offers(user, "Drop shadow")
        user.key(Qt.Key.Key_E)
        assert not self._offers(user, "Drop shadow")

    def test_editing_a_fixed_box_keeps_its_size(self, user: User) -> None:
        """The box shows while typing; re-editing changes the words, not the box."""
        styles = user.window.session.styles
        styles.set(ToolId.TEXT, replace(styles.get(ToolId.TEXT), fill=BLUE))
        user.key(Qt.Key.Key_T)
        user.drag((100, 100), (260, 200))
        user.type_text("One")
        typing_new = user.window.canvas.viewport().grab().toImage()
        editor = user.window.canvas.editors.widget
        assert isinstance(editor, QTextEdit)
        inset = Renderer.text_inset(styles.get(ToolId.TEXT))
        wrap_width = user.window.canvas.rect_to_view(
            Rect(100, 100, 160, 100).adjusted(-inset)
        ).width()
        assert editor.viewport().width() == round(wrap_width)
        user.key(Qt.Key.Key_Escape)
        added = user.window.session.document.annotations[0]
        assert isinstance(added, TextNote)

        user.click((120, 120))
        editor = QApplication.focusWidget()
        assert editor is not None
        assert not isinstance(editor, QPlainTextEdit)
        user.type_text(" two")
        typing_again = user.window.canvas.viewport().grab().toImage()
        user.key(Qt.Key.Key_Escape)

        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert note.text == "One two"
        assert note.rect == added.rect
        corner = user.view_point(250, 195)
        for image in (typing_new, typing_again):
            assert image.pixelColor(corner) == QtConvert.color(BLUE)

    def test_bar_changes_while_editing_finish_the_typing_first(
        self, user: User
    ) -> None:
        """Auto-fit or alignment pressed mid-edit commits the text, then applies."""
        user.key(Qt.Key.Key_T)
        user.drag((100, 100), (300, 220))
        user.type_text("One")
        user.key(Qt.Key.Key_Escape)
        user.click((120, 120))
        user.type_text(" two")

        self._style_action(user, "Center horizontally").trigger()

        centered = user.window.session.document.annotations[0]
        assert isinstance(centered, TextNote)
        assert centered.text == "One two"
        assert centered.style.h_align is HAlign.CENTER
        assert user.window.canvas.editors.widget is None

        user.click((120, 120))
        user.type_text("!")
        self._style_action(user, "Size the box to its text").trigger()

        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert note.auto_fit
        assert note.text == "One two!"
        assert note.rect.width < 150
        assert user.window.canvas.editors.widget is None

    def test_editing_text_selects_it_for_the_style_bar(self, user: User) -> None:
        """Opening a note's editor selects it, so bar changes reach that note."""
        user.key(Qt.Key.Key_T)
        user.drag((40, 40), (200, 100))
        user.type_text("A")
        user.key(Qt.Key.Key_Escape)
        user.drag((40, 160), (200, 240))
        user.type_text("B")
        user.key(Qt.Key.Key_Escape)
        first, second = user.window.session.document.annotations
        assert user.window.session.selection.ids == (second.id,)

        user.click((60, 60))
        self._style_action(user, "Size the box to its text").trigger()

        a, b = user.window.session.document.annotations
        assert isinstance(a, TextNote)
        assert isinstance(b, TextNote)
        assert a.auto_fit
        assert not b.auto_fit
        assert first.id == a.id


class TestFormattedWords:
    """Bold, italic, and underline on single words while typing."""

    @staticmethod
    def _bar_action(user: User, tip: str) -> QAction:
        """Return the style-bar toggle with tooltip ``tip``."""
        return next(a for a in user.window.findChildren(QAction) if a.toolTip() == tip)

    @staticmethod
    def _select_left(user: User, count: int) -> None:
        """Extend the selection ``count`` characters to the left."""
        for _ in range(count):
            user.key(Qt.Key.Key_Left, SHIFT)

    def test_ctrl_u_underlines_one_word_of_a_box_label(self, user: User) -> None:
        """Selecting a word in a rectangle's label and pressing Ctrl+U marks it."""
        user.key(Qt.Key.Key_R)
        user.drag((100, 100), (380, 220))
        user.type_text("one two three")
        for _ in range(6):
            user.key(Qt.Key.Key_Left)
        self._select_left(user, 3)

        user.shortcut("Ctrl+U")
        assert self._bar_action(user, "Underline (Ctrl+U)").isChecked()
        user.key(Qt.Key.Key_Escape)

        box = user.window.session.document.annotations[0]
        assert getattr(box, "text", None) == "one two three"
        assert getattr(box, "spans", None) == (TextSpan(4, 7, underline=True),)
        assert not box.style.underline
        assert not self._bar_action(user, "Underline (Ctrl+U)").isChecked()

        user.key(Qt.Key.Key_F2)
        user.key(Qt.Key.Key_Escape)
        assert user.window.session.document.annotations[0] == box
        assert user.window.action("undo").text().replace("&", "") == "Undo Edit label"

    def test_ctrl_b_switches_bold_for_what_is_typed_next(self, user: User) -> None:
        """Ctrl+B with no selection types bold until pressed again."""
        user.key(Qt.Key.Key_T)
        user.click((40, 40))
        user.shortcut("Ctrl+B")
        user.type_text("Bold")
        user.shortcut("Ctrl+B")
        user.type_text(" plain")
        user.key(Qt.Key.Key_Escape)

        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert note.text == "Bold plain"
        assert note.spans == (TextSpan(0, 4, bold=True),)
        plain_width = Renderer.measure_text(note.text, note.style)[0]
        assert note.rect.width > plain_width

    def test_bar_buttons_format_the_selected_words_only(self, user: User) -> None:
        """B and I on the bar format the selection while typing, not all text."""
        user.key(Qt.Key.Key_T)
        user.drag((100, 100), (300, 220))
        user.type_text("one two")
        user.key(Qt.Key.Key_Home)
        for _ in range(3):
            user.key(Qt.Key.Key_Right, SHIFT)

        self._bar_action(user, "Bold (Ctrl+B)").trigger()
        self._bar_action(user, "Italic (Ctrl+I)").trigger()

        assert user.window.canvas.editors.is_open
        user.key(Qt.Key.Key_End)
        assert not self._bar_action(user, "Bold (Ctrl+B)").isChecked()
        user.key(Qt.Key.Key_Escape)
        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert note.spans == (TextSpan(0, 3, bold=True, italic=True),)
        assert not note.style.bold

    def test_bar_while_typing_without_a_selection_formats_all_text(
        self, user: User
    ) -> None:
        """With only a caret, the bar finishes typing and formats the whole note."""
        user.key(Qt.Key.Key_T)
        user.drag((100, 100), (300, 220))
        user.type_text("all")

        self._bar_action(user, "Underline (Ctrl+U)").trigger()

        assert not user.window.canvas.editors.is_open
        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert note.text == "all"
        assert note.style.underline
        assert note.spans == ()

    def test_bar_without_a_selection_formats_all_text(self, user: User) -> None:
        """Bold on the bar for a selected note bolds everything, clearing bold words."""
        user.key(Qt.Key.Key_T)
        user.drag((100, 100), (300, 220))
        user.type_text("one two")
        self._select_left(user, 3)
        user.shortcut("Ctrl+B")
        user.shortcut("Ctrl+U")
        user.key(Qt.Key.Key_Escape)
        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert note.spans == (TextSpan(4, 7, bold=True, underline=True),)

        self._bar_action(user, "Bold (Ctrl+B)").trigger()

        bolded = user.window.session.document.annotations[0]
        assert isinstance(bolded, TextNote)
        assert bolded.style.bold
        assert bolded.spans == (TextSpan(4, 7, underline=True),)

        user.click((120, 120))
        user.type_text("!")
        user.key(Qt.Key.Key_Escape)
        edited = user.window.session.document.annotations[0]
        assert isinstance(edited, TextNote)
        assert edited.text == "one two!"
        # Typing after an underlined word continues it, as in word processors
        assert edited.spans == (TextSpan(4, 8, underline=True),)

    def _editor(self, user: User) -> QPlainTextEdit | QTextEdit:
        """Return the open inline text editor."""
        widget = user.window.canvas.editors.widget
        assert isinstance(widget, (QPlainTextEdit, QTextEdit))
        return widget

    def test_words_after_an_emoji_keep_their_format(self, user: User) -> None:
        """Formats land on the right characters after characters Qt counts twice."""
        user.key(Qt.Key.Key_R)
        user.drag((100, 100), (380, 220))
        self._editor(user).insertPlainText("\U0001f600 ab")
        user.key(Qt.Key.Key_Left, SHIFT)

        user.shortcut("Ctrl+U")
        user.key(Qt.Key.Key_Escape)

        box = user.window.session.document.annotations[0]
        assert getattr(box, "text", None) == "\U0001f600 ab"
        assert getattr(box, "spans", None) == (TextSpan(3, 4, underline=True),)

        user.key(Qt.Key.Key_F2)
        editor = self._editor(user)
        cursor = editor.textCursor()
        cursor.setPosition(4)  # UTF-16: the emoji, a space, then "a"
        cursor.setPosition(5, cursor.MoveMode.KeepAnchor)
        editor.setTextCursor(cursor)
        assert self._bar_action(user, "Underline (Ctrl+U)").isChecked()

    @pytest.mark.parametrize("auto_fit", [True, False], ids=["auto-fit", "fixed"])
    def test_copy_paste_keeps_word_formats(self, user: User, *, auto_fit: bool) -> None:
        """Copying a bold word and pasting it elsewhere keeps it bold."""
        user.key(Qt.Key.Key_T)
        if auto_fit:
            user.click((40, 40))
        else:
            user.drag((40, 40), (380, 200))
        user.type_text("one two")
        self._select_left(user, 3)
        user.shortcut("Ctrl+B")
        user.shortcut("Ctrl+C")
        user.key(Qt.Key.Key_Home)
        user.shortcut("Ctrl+V")
        user.key(Qt.Key.Key_Escape)

        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert note.text == "twoone two"
        assert note.spans == (TextSpan(0, 3, bold=True), TextSpan(7, 10, bold=True))

    def test_paste_from_elsewhere_is_plain_text(self, user: User) -> None:
        """Text from other apps, or a damaged copy, pastes without formatting."""
        user.key(Qt.Key.Key_T)
        user.drag((40, 40), (380, 200))
        editor = self._editor(user)
        mime = QMimeData()
        mime.setText("plain")
        mime.setHtml("<b>plain</b>")
        editor.insertFromMimeData(mime)
        broken = QMimeData()
        broken.setText("!")
        broken.setData("application/x-verdiclip-rich-text", b'{"text": "?"}')
        editor.insertFromMimeData(broken)
        outside = QMimeData()
        outside.setText("?")
        outside.setData(
            "application/x-verdiclip-rich-text",
            b'{"text": "?", "runs": [[0, 5, true, false, false]]}',
        )
        editor.insertFromMimeData(outside)
        user.key(Qt.Key.Key_Escape)

        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert note.text == "plain!?"
        assert note.spans == ()

    def test_bar_unbolds_a_bold_word_in_plain_text(self, user: User) -> None:
        """B shows on for a bold word; pressing it with no selection unbolds all."""
        user.key(Qt.Key.Key_T)
        user.drag((100, 100), (300, 220))
        user.type_text("one two")
        self._select_left(user, 3)
        user.shortcut("Ctrl+B")
        user.key(Qt.Key.Key_Left)
        user.key(Qt.Key.Key_Right)
        bold = self._bar_action(user, "Bold (Ctrl+B)")
        assert bold.isChecked()

        bold.trigger()

        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert not note.style.bold
        assert note.spans == ()

    def test_toggling_a_selection_across_lines_switches_back(self, user: User) -> None:
        """Bold twice on two selected lines leaves them plain."""
        user.key(Qt.Key.Key_T)
        user.drag((100, 100), (300, 220))
        user.type_text("one")
        user.key(Qt.Key.Key_Return)
        user.type_text("two")
        user.shortcut("Ctrl+A")

        user.shortcut("Ctrl+B")
        assert self._bar_action(user, "Bold (Ctrl+B)").isChecked()
        user.shortcut("Ctrl+B")
        assert not self._bar_action(user, "Bold (Ctrl+B)").isChecked()
        user.key(Qt.Key.Key_Escape)

        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert note.text == "one\ntwo"
        assert note.spans == ()

    def test_undo_while_typing_updates_the_bar(self, user: User) -> None:
        """Undoing a format shows it gone, and B then bolds again."""
        user.key(Qt.Key.Key_R)
        user.drag((100, 100), (380, 220))
        user.type_text("one two")
        self._select_left(user, 3)
        user.shortcut("Ctrl+B")
        bold = self._bar_action(user, "Bold (Ctrl+B)")
        assert bold.isChecked()

        user.shortcut("Ctrl+Z")
        assert not bold.isChecked()
        user.key(Qt.Key.Key_End)
        self._select_left(user, 3)
        assert not bold.isChecked()
        bold.trigger()
        user.key(Qt.Key.Key_Escape)

        box = user.window.session.document.annotations[0]
        assert getattr(box, "spans", None) == (TextSpan(4, 7, bold=True),)

    def test_reediting_crlf_text_keeps_formats_on_their_words(self, user: User) -> None:
        """Text with Windows line breaks (from ctl) keeps its formats when edited."""
        session = user.window.session
        note = TextNote(
            rect=Rect(100, 100, 200, 120),
            text="one\r\ntwo",
            auto_fit=False,
            spans=(TextSpan(5, 8, underline=True),),
        )
        session.document.insert([(0, note)])
        user.key(Qt.Key.Key_T)

        user.click((120, 120))
        user.key(Qt.Key.Key_Escape)

        edited = session.document.annotations[0]
        assert isinstance(edited, TextNote)
        assert edited.text == "one\ntwo"
        assert edited.spans == (TextSpan(4, 7, underline=True),)

    def test_chrome_refresh_keeps_the_typed_words_format(self, user: User) -> None:
        """A refresh while typing still shows the selected words' format on the bar."""
        user.key(Qt.Key.Key_T)
        user.drag((100, 100), (300, 220))
        user.type_text("one two")
        self._select_left(user, 3)
        user.shortcut("Ctrl+B")
        bold = self._bar_action(user, "Bold (Ctrl+B)")

        user.window._sync_style_bar()

        assert bold.isChecked()
        bold.trigger()
        user.key(Qt.Key.Key_Escape)
        note = user.window.session.document.annotations[0]
        assert isinstance(note, TextNote)
        assert note.spans == ()


class TestLook:
    """What the redesigned chrome tells the user."""

    def test_style_bar_has_no_text_labels(self, user: User) -> None:
        """UX-SEL-12: icons and tooltips say what each control sets."""
        bar = user.window.findChild(StyleBar)
        assert isinstance(bar, StyleBar)
        for tool in ToolId:
            user.window.activate_tool(tool)
            assert not any(x.text() for x in bar.findChildren(QLabel)), tool
            for group in bar.row.shown_groups:
                assert all(w.toolTip() for w in group.widgets), tool

        user.window.activate_tool(ToolId.SELECT)
        assert all(group.yields for group in bar.row.shown_groups)

    def test_zoom_buttons_beside_the_percentage(self, user: User) -> None:
        """UX-NAV-05: the status bar zooms with one click either way."""
        before = user.window.canvas.zoom
        buttons = {
            b.defaultAction(): b
            for b in user.window.statusBar().findChildren(QToolButton)
        }

        def press(name: str) -> None:
            button = buttons[user.window.action(name)]
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)

        press("zoom_in")
        assert user.window.canvas.zoom > before
        press("zoom_out")
        assert user.window.canvas.zoom == pytest.approx(before)

    def test_copy_image_is_the_only_button_beside_the_bar(self, user: User) -> None:
        """UX-OUT-01: one button stands out at the row's end, and it copies."""
        button = user.window.findChild(QToolButton, "primaryAction")
        assert isinstance(button, QToolButton)
        assert button.toolTip() == "Copy image (Ctrl+Shift+C)"
        bar = user.window.findChild(StyleBar)
        assert isinstance(bar, StyleBar)
        top = user.window.menuWidget()
        assert top is not None
        strip = user.window.tab_bar  # Its scroll arrows are buttons too
        shown = [
            b
            for b in top.findChildren(QToolButton)
            if b.isVisible() and not strip.isAncestorOf(b) and not bar.isAncestorOf(b)
        ]
        assert shown == [button]

        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

        assert not QGuiApplication.clipboard().image().isNull()
