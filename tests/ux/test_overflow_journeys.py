"""Journeys through toolbars that are too long for their window (UX-G-09)."""

from __future__ import annotations

import math
from collections.abc import Callable
from itertools import pairwise

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QColor, QCursor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QFontComboBox,
    QSpinBox,
    QToolBar,
    QToolButton,
    QWidget,
)
from pytestqt.qtbot import QtBot
from tests.ux.conftest import NO_MODS, User

from verdiclip.document.style import Style
from verdiclip.editor.chrome import ChromeStyle
from verdiclip.editor.contracts import EditorOptions
from verdiclip.editor.factory import create_editor_window
from verdiclip.editor.overflow import OverflowRow
from verdiclip.editor.session import ToolId
from verdiclip.editor.style_bar import FIELD_LAYOUT, StyleBar, TextFit
from verdiclip.editor.window import ROOMY_WIDTH
from verdiclip.output.delivery import ImageDelivery
from verdiclip.settings import OutputSettings

pytestmark = pytest.mark.ux

NARROW = (460, 500)
SHORT = (900, 360)


def row_of(user: User, bar_title: str) -> OverflowRow:
    """Return the controls of the bar named ``bar_title``."""
    bars = user.window.findChildren(QToolBar)
    bar = next(b for b in bars if b.windowTitle() == bar_title)
    row = bar.findChild(OverflowRow)
    assert isinstance(row, OverflowRow)
    return row


def area(user: User, widget: QWidget) -> QRect:
    """Return where ``widget`` is in the window."""
    return QRect(widget.mapTo(user.window, QPoint(0, 0)), widget.size())


def press(widget: QWidget) -> None:
    """Click ``widget`` and let the window lay out."""
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    QApplication.processEvents()


def button(user: User, tip: str) -> QToolButton:
    """Return the button whose tooltip starts with ``tip``."""
    buttons = user.window.findChildren(QToolButton)
    return next(b for b in buttons if b.toolTip().startswith(tip))


@pytest.fixture
def style_row(user: User) -> OverflowRow:
    """The style bar of a window too narrow for the Text tool's options."""
    user.key(Qt.Key.Key_T)
    user.window.resize(*NARROW)
    QApplication.processEvents()
    return row_of(user, "Style")


class TestStyleOptions:
    """Style options past the window's edge."""

    def test_panel_opens_at_once_under_its_button(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """UX-G-09: hidden options show right-aligned below the bar, in a border."""
        bold = button(user, "Bold")
        assert style_row.more.isVisible()
        assert not bold.isVisible()
        canvas_before = area(user, user.window.canvas)

        press(style_row.more)
        user.snap("panel")

        assert bold.isVisible()
        panel, more = area(user, style_row.panel), area(user, style_row.more)
        assert panel.right() == more.right()
        assert panel.top() > more.bottom()
        assert user.window.rect().contains(panel)
        assert panel.contains(area(user, bold))
        assert area(user, user.window.canvas) == canvas_before
        shot = style_row.panel.grab().toImage()
        ratio = shot.devicePixelRatio()
        edge = shot.pixelColor(0, round(panel.height() * ratio / 2))
        inside = shot.pixelColor(round(3 * ratio), round(3 * ratio))
        assert edge == user.window.palette().dark().color()
        assert edge != inside

    def test_button_is_as_large_as_the_other_controls(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """UX-G-09: the button is as easy to hit as its neighbors."""
        color = button(user, "Text color")

        assert style_row.more.width() >= color.width()
        assert style_row.more.height() >= color.height()
        assert style_row.more.toolTip() == "More options"

    def test_options_work_and_keep_the_panel_open(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """Several options can be set in one visit."""
        press(style_row.more)

        press(button(user, "Bold"))
        press(button(user, "Drop shadow"))

        style = user.window.session.styles.get(ToolId.TEXT)
        assert (style.bold, style.shadow) == (True, True)
        assert style_row.is_open

    def test_second_click_closes(self, user: User, style_row: OverflowRow) -> None:
        """UX-G-09: the button also closes the panel."""
        press(style_row.more)
        press(style_row.more)

        assert not style_row.panel.isVisible()
        assert not button(user, "Bold").isVisible()

    def test_click_on_the_image_closes_and_still_counts(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """UX-G-09: a click elsewhere closes the panel and does its own job."""
        press(style_row.more)

        user.click((60, 200))

        assert not style_row.is_open
        assert user.window.canvas.editors.is_open

    def test_escape_closes_the_panel_before_leaving_the_tool(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """UX-SEL-09: the panel is one level, even with the keyboard in it."""
        press(style_row.more)
        size = next(
            s
            for s in style_row.panel.findChildren(QSpinBox)
            if s.toolTip() == "Font size"
        )
        size.setFocus()

        user.key(Qt.Key.Key_Escape)
        after_first = (style_row.is_open, user.window.canvas.hasFocus())
        on_text = user.window.action("tool_text").isChecked()
        user.key(Qt.Key.Key_Escape)

        assert after_first == (False, True)
        assert on_text
        assert user.window.action("tool_select").isChecked()

    def test_room_for_everything_brings_the_options_back(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """Widening the window empties the panel and hides the button."""
        press(style_row.more)

        user.window.resize(1200, 700)
        QApplication.processEvents()

        assert not style_row.more.isVisible()
        assert not style_row.panel.isVisible()
        assert button(user, "Bold").isVisible()
        assert not style_row.hidden_groups

    def test_panel_stays_put_and_follows_the_window(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """An open panel settles, then stays lined up as the window resizes."""
        press(style_row.more)
        user.window.resize(480, 500)
        QApplication.processEvents()

        assert style_row.is_open
        panel, more = area(user, style_row.panel), area(user, style_row.more)
        assert panel.right() == more.right()

    def test_very_narrow_window_wraps_the_panel(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """Options that don't fit in one line go on the next."""
        user.window.resize(400, 500)
        bar = style_row.parent()
        assert isinstance(bar, StyleBar)
        bar.show_for(FIELD_LAYOUT[ToolId.TEXT], Style(), TextFit.FIXED)
        QApplication.processEvents()
        press(style_row.more)

        panel = area(user, style_row.panel)
        font = style_row.panel.findChildren(QFontComboBox)[0]
        assert user.window.rect().contains(panel)
        assert (
            area(user, button(user, "Align bottom")).top() > area(user, font).bottom()
        )

    def test_panel_never_outgrows_the_window_as_it_rewraps(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """Lines between groups count when the panel is wrapped again."""
        user.window.resize(400, 500)
        QApplication.processEvents()
        press(style_row.more)

        for width in range(400, 480, 2):
            user.window.resize(width, 500)
            QApplication.processEvents()
            panel = area(user, style_row.panel)
            assert user.window.rect().contains(panel), width
            for group in style_row.hidden_groups:
                for widget in group.widgets:
                    assert panel.contains(area(user, widget)), width

    def test_closing_the_last_tab_closes_the_panel(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """UX-TAB-07: an empty window offers no style options."""
        user.window.set_keep_open_when_empty(keep=True)
        user.window.session.history.mark_delivered()
        press(style_row.more)

        user.window.close_tab()
        press(style_row.more)

        assert user.window.isVisible()
        assert not style_row.panel.isVisible()

    def test_hiding_the_window_closes_the_panel(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """A window that comes back does so without a stale panel."""
        press(style_row.more)

        user.window.hide()
        user.window.show()

        assert not style_row.is_open
        assert not style_row.panel.isVisible()

    def test_click_between_the_options_keeps_the_panel_open(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """A press on the panel's own surface is not a press elsewhere."""
        press(style_row.more)
        corner = area(user, style_row.panel).topLeft() + QPoint(3, 3)

        # Through the native window, which passes on what the panel ignores
        QTest.mouseClick(
            user.window.windowHandle(), Qt.MouseButton.LeftButton, NO_MODS, corner
        )

        assert style_row.is_open

    def test_click_in_another_editor_closes_the_panel(
        self,
        user: User,
        style_row: OverflowRow,
        open_editor: Callable[[QImage], User],
        sample_image: QImage,
    ) -> None:
        """UX-G-09: a click in any editor counts as a click elsewhere."""
        other = open_editor(sample_image)
        press(style_row.more)

        other.click((60, 200))

        assert user.window.isVisible()
        assert not style_row.is_open

    def test_choosing_a_color_from_the_panel_keeps_it_open(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """A menu opened from the panel is part of using it."""
        user.window.resize(400, 500)
        QApplication.processEvents()
        press(style_row.more)
        menu = button(user, "Outline color").menu()
        assert menu is not None
        # A menu opened under the pointer closes on a click that didn't move
        QTest.mouseMove(user.window.canvas.viewport(), user.view_point(50, 50))
        assert QCursor.pos().y() > 100
        menu.popup(QPoint(0, 0))

        at = menu.actionGeometry(menu.actions()[1]).center()
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, NO_MODS, at)

        assert not user.window.session.styles.get(ToolId.TEXT).outline.is_transparent
        assert style_row.is_open

    def test_moves_while_open_ignore_the_panel(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """Pointing at the image doesn't close the panel."""
        press(style_row.more)

        QTest.mouseMove(user.window.canvas.viewport(), user.view_point(50, 50))
        QApplication.sendEvent(user.window.canvas, QEvent(QEvent.Type.User))

        assert style_row.is_open


def test_font_list_has_room_for_long_names(user: User) -> None:
    """The font list keeps its full width even where Qt asks for less."""
    user.window.resize(1200, 700)
    user.key(Qt.Key.Key_T)
    QApplication.processEvents()

    fonts = row_of(user, "Style").findChildren(QFontComboBox)[0]

    least = min(fonts.minimumSizeHint().width(), fonts.maximumWidth())
    assert fonts.width() >= least


class TestImageCommands:
    """The commands for the whole image, before the tool's options."""

    NAMES = (
        "undo",
        "redo",
        "rotate_left",
        "rotate_right",
        "flip_horizontal",
        "flip_vertical",
        "resize",
    )

    def buttons(self, user: User) -> list[QToolButton]:
        """Return their buttons in the row, from left to right."""
        actions = [user.window.action(name) for name in self.NAMES]
        found = row_of(user, "Style").findChildren(QToolButton)
        shown = [b for b in found if b.isVisible() and b.defaultAction() in actions]
        return sorted(shown, key=lambda b: b.x())

    def test_they_stay_in_place_for_every_tool(self, user: User) -> None:
        """UX-G-13: no tool hides or moves them, or leaves the row empty."""
        user.window.resize(1300, 700)
        QApplication.processEvents()
        places = [area(user, b) for b in self.buttons(user)]
        actions = [b.defaultAction() for b in self.buttons(user)]

        assert actions == [user.window.action(name) for name in self.NAMES]
        assert places[0].left() < 20
        for tool in ToolId:
            user.window.activate_tool(tool)
            assert [area(user, b) for b in self.buttons(user)] == places, tool

    def test_a_click_acts_on_the_image(self, user: User) -> None:
        """UX-IMG-01: rotate and undo work from the row."""
        user.window.resize(1300, 700)
        QApplication.processEvents()
        crop = user.window.session.document.crop
        undo, _redo, _left, right, *_ = self.buttons(user)
        assert not undo.isEnabled()

        press(right)
        turned = user.window.session.document.crop
        assert (turned.width, turned.height) == (crop.height, crop.width)

        press(undo)
        assert user.window.session.document.crop == crop

    def test_they_make_way_for_the_options(self, user: User) -> None:
        """UX-G-09: in a narrow window they go behind the button first."""
        user.key(Qt.Key.Key_R)
        user.window.resize(700, 500)
        QApplication.processEvents()
        row = row_of(user, "Style")

        assert row.hidden_groups
        assert all(group.yields for group in row.hidden_groups)

        press(row.more)
        resize = user.window.action("resize")
        buttons = row.panel.findChildren(QToolButton)
        assert any(b.isVisible() and b.defaultAction() is resize for b in buttons)


class TestLines:
    """Lines between groups of controls."""

    def test_lines_only_stand_between_controls(self, user: User) -> None:
        """UX-SEL-12: no tool begins with a stray line or runs groups together."""
        user.window.resize(1300, 700)
        QApplication.processEvents()
        row = row_of(user, "Style")
        for tool in ToolId:
            user.window.activate_tool(tool)
            lines = [g.has_line for g in row.shown_groups]
            groups = row.shown_groups
            expected = [
                after.starts_section or before.yields != after.yields
                for before, after in pairwise(groups)
            ]
            assert not any(lines[:1]), tool
            assert lines[1:] == expected, tool

    def test_panel_begins_without_a_line(
        self, user: User, style_row: OverflowRow
    ) -> None:
        """The first hidden group has nothing to be set off from."""
        press(style_row.more)

        assert user.window.isVisible()
        assert not style_row.hidden_groups[0].has_line


class TestHiddenTools:
    """Tools below the window's edge."""

    @pytest.fixture
    def tool_row(self, user: User) -> OverflowRow:
        """The tools of a window too short for all of them."""
        user.window.resize(*SHORT)
        QApplication.processEvents()
        return row_of(user, "Tools")

    def test_panel_opens_beside_the_button(
        self, user: User, tool_row: OverflowRow
    ) -> None:
        """UX-G-09: hidden tools open beside the palette, inside the window."""
        press(tool_row.more)
        user.snap("tools panel")

        panel, more = area(user, tool_row.panel), area(user, tool_row.more)
        assert panel.left() > more.right()
        assert panel.bottom() == more.bottom()
        assert panel.top() >= area(user, tool_row).top()
        for group in tool_row.hidden_groups:
            for widget in group.widgets:
                assert widget.isVisible()
                assert panel.contains(area(user, widget))

    def test_choosing_a_tool_closes_the_panel(
        self, user: User, tool_row: OverflowRow
    ) -> None:
        """One click picks a hidden tool and clears the way to draw."""
        press(tool_row.more)

        press(button(user, "Obfuscate"))

        assert user.window.action("tool_obfuscate").isChecked()
        assert not tool_row.is_open

    def test_button_is_lit_while_it_hides_the_active_tool(
        self, user: User, tool_row: OverflowRow
    ) -> None:
        """UX-TL-01: the palette still shows where the active tool is."""

        def look() -> QColor:
            return tool_row.more.grab().toImage().pixelColor(6, 12)

        plain = look()
        user.key(Qt.Key.Key_O)
        lit = look()
        user.key(Qt.Key.Key_V)

        assert lit != plain
        assert look() == plain

    def test_arrow_is_drawn_in_the_theme_ink(
        self, user: User, tool_row: OverflowRow
    ) -> None:
        """UX-G-12: the arrow to hidden controls is as clear as the tools."""
        ink: QColor = user.window.palette().windowText().color()
        for row in (tool_row, row_of(user, "Style")):
            image = row.more.icon().pixmap(48, 48).toImage()
            drawn = {
                image.pixelColor(x, y).name()
                for x in range(image.width())
                for y in range(image.height())
                if image.pixelColor(x, y).alpha() == 255
            }
            assert drawn == {ink.name()}


@pytest.mark.parametrize("large", [False, True])
def test_smallest_window_fits_both_panels(
    user: User, qtbot: QtBot, output_settings: OutputSettings, *, large: bool
) -> None:
    """UX-G-09: no hidden control is out of reach, whatever the window's size."""
    window = create_editor_window(
        user.window.session,
        ImageDelivery(output_settings),
        EditorOptions(large_controls=large),
    )
    qtbot.addWidget(window)
    window.resize(1, 1)
    window.show()
    window.activate_tool(ToolId.TEXT)
    window._style_bar.show_for(FIELD_LAYOUT[ToolId.TEXT], Style(), TextFit.FIXED)
    for row in window.findChildren(OverflowRow):
        press(row.more)
        panel = QRect(row.panel.mapTo(window, QPoint(0, 0)), row.panel.size())
        assert row.is_open
        assert window.rect().contains(panel)


def test_bars_leave_the_height_to_the_image(user: User) -> None:
    """UX-G-13: style bar and tabs together take little of the window."""
    top = user.window.canvas.mapTo(user.window, QPoint(0, 0)).y()
    assert top <= 80


def test_options_never_move_the_image(user: User) -> None:
    """UX-G-13: their row stays for a tool without any."""
    canvas = user.window.canvas
    before = area(user, canvas)
    top = user.window.menuWidget()
    assert top is not None
    top_row = area(user, top)
    for tool in ToolId:
        user.window.activate_tool(tool)
        QApplication.processEvents()
        assert area(user, canvas) == before, tool
        assert top_row.contains(area(user, row_of(user, "Style"))), tool


def test_lines_set_the_areas_apart(user: User) -> None:
    """UX-G-15: options, tools, and status bar each end in a visible line."""
    window = user.window
    window.resize(1040, 600)
    window.activate_tool(ToolId.RECTANGLE)
    QApplication.processEvents()
    shot = window.grab().toImage()
    line = ChromeStyle(window.palette()).area_line.name()
    tools = row_of(user, "Tools")
    top = window.menuWidget()
    assert top is not None
    under = area(user, top).bottom()
    tool_bar = tools.parentWidget()
    assert tool_bar is not None
    beside = area(user, tool_bar).right()
    status = area(user, window.statusBar())

    def has_line(x: int, y: int) -> bool:
        # Anywhere in the scaled pixel: a line can be thinner than one
        scale = shot.devicePixelRatio()
        columns = range(int(x * scale), math.ceil((x + 1) * scale))
        rows = range(int(y * scale), math.ceil((y + 1) * scale))
        return any(shot.pixelColor(c, r).name() == line for c in columns for r in rows)

    assert has_line(5, under)
    assert has_line(1000, under)
    assert has_line(beside, 300)
    assert has_line(500, status.top())


def test_new_window_shows_every_option_of_a_tool(
    open_editor: Callable[[QImage], User],
) -> None:
    """UX-G-13: even for a tiny capture, no shape option starts out hidden."""
    tiny = QImage(40, 30, QImage.Format.Format_ARGB32)
    window = open_editor(tiny).window
    most = (window.screen().availableGeometry().size() * 0.85).width()
    assert window._initial_size().width() == max(720, min(most, ROOMY_WIDTH))

    window.resize(ROOMY_WIDTH, 600)
    QApplication.processEvents()
    for tool in ToolId:
        window.activate_tool(tool)
        assert not window._style_bar.row.hidden_groups, tool
