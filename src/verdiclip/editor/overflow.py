"""A toolbar's controls, with those that don't fit in a panel behind a button.

Qt's own toolbar overflow can't be styled or placed: its button is 12 px wide,
and it unfolds by growing the bar, with the rest in a new row at the far end.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, override

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QHideEvent, QKeyEvent, QPointerEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QMainWindow,
    QSizePolicy,
    QToolButton,
    QWidget,
)

SPACING: Final = 3
# A 1 px line and the space around it, which the toolbar style sheet leaves
LINE_ROOM: Final = 9
PANEL_PADDING: Final = 6
# Between the bar and its panel, and the least room kept at the window's edges
PANEL_GAP: Final = 2
# Only these change what a control needs; measuring them all is slow
RESIZING_EVENTS: Final = (QEvent.Type.StyleChange, QEvent.Type.FontChange)
MORE_TIP: Final = "More options"


class ControlGroup:
    """Controls that stay together, such as a label and its field.

    Not a widget, since each one makes every editor window slower to open.
    """

    def __init__(
        self,
        widgets: Sequence[QWidget],
        *,
        line: bool,
        upright: bool,
        yields: bool = False,
    ) -> None:
        self.wanted = True
        self.yields = yields
        self.widgets = tuple(widgets)
        self.starts_section = line
        self._upright = upright
        self._line: QFrame | None = None  # Made when first shown
        self._sizes: list[QSize] = []  # Measuring a control is slow

    @property
    def has_line(self) -> bool:
        """True when a line sets this group off from the one before it."""
        return self._line is not None and not self._line.isHidden()

    def move_to(self, home: QWidget) -> None:
        """Make the controls children of ``home``, if they aren't already."""
        for widget in (*self.widgets, self._line):
            if widget is not None and widget.parentWidget() is not home:
                widget.setParent(home)

    def set_shown(self, *, shown: bool) -> None:
        """Show or hide the controls; ``place`` shows the line."""
        for widget in self.widgets:
            if widget.isHidden() == shown:
                widget.setVisible(shown)
        if not shown and self._line is not None:
            self._line.hide()

    def size_needed(self, *, line: bool) -> QSize:
        """Return the size of the controls, and of the line if one goes before."""
        sizes = self._measured()
        gaps = SPACING * (len(sizes) - 1)
        if line:
            gaps += LINE_ROOM + SPACING
        widths, heights = [z.width() for z in sizes], [z.height() for z in sizes]
        if self._upright:
            return QSize(max(widths), sum(heights) + gaps)
        return QSize(sum(widths) + gaps, max(heights))

    def place(self, at: QPoint, thick: int, *, line: bool) -> None:
        """Lay the controls out from ``at``, each ``thick`` across the bar."""
        at = QPoint(at)
        if line:
            if self._line is None:
                self._line = QFrame(self.widgets[0].parentWidget())
                self._line.setObjectName("rule" if self._upright else "divider")
            self._line.show()
            self._put(self._line, at, LINE_ROOM, thick)
        elif self._line is not None:
            self._line.hide()
        for widget, size in zip(self.widgets, self._measured(), strict=True):
            length = size.height() if self._upright else size.width()
            self._put(widget, at, length, thick)

    def forget_sizes(self) -> None:
        """Measure the controls again, since their contents may have changed."""
        self._sizes = []

    def _measured(self) -> list[QSize]:
        """Return the size each control needs."""
        if not self._sizes:
            self._sizes = [self.size_of(widget) for widget in self.widgets]
        return self._sizes

    def _put(self, widget: QWidget, at: QPoint, length: int, thick: int) -> None:
        """Give ``widget`` its place and move ``at`` past it."""
        size = QSize(thick, length) if self._upright else QSize(length, thick)
        widget.setGeometry(QRect(at, size))
        if self._upright:
            at.setY(at.y() + length + SPACING)
        else:
            at.setX(at.x() + length + SPACING)

    @staticmethod
    def size_of(widget: QWidget) -> QSize:
        """Return the size ``widget`` needs, style sheet included."""
        widget.ensurePolished()
        # A font list's least size can exceed the size it asks for
        size = widget.sizeHint().expandedTo(widget.minimumSizeHint())
        # The style sheet can raise the least size past the largest; it then wins
        return size.boundedTo(widget.maximumSize()).expandedTo(widget.minimumSize())


class OverflowRow(QWidget):
    """Lays out control groups along a bar and moves the last ones to a panel.

    Groups that yield go first, wherever they are in the bar.

    The panel lies over the canvas beside the "more" button, lined up with the
    bar's end, and closes on a second click, a click elsewhere, or ``Esc``.
    """

    focus_released = Signal()  # The panel closed around the focused control

    def __init__(
        self,
        orientation: Qt.Orientation = Qt.Orientation.Horizontal,
        *,
        closes_on_choice: bool = False,
    ) -> None:
        super().__init__()
        self._upright = orientation is Qt.Orientation.Vertical
        self._groups: list[ControlGroup] = []
        self._hidden: list[ControlGroup] = []
        self._closes_on_choice = closes_on_choice
        self._arranging = False
        self._thickness: int | None = None
        self._more_size: QSize | None = None
        self.more = QToolButton(self)
        self.more.setObjectName("more")
        self.more.setCheckable(True)
        self.more.setToolTip(MORE_TIP)
        self.more.setAccessibleName(MORE_TIP)
        self.more.toggled.connect(self._show_panel)
        self.more.hide()
        # Reparented to the window when it opens, so it can cover the canvas
        self.panel = QFrame(self)
        self.panel.setObjectName("overflow")
        self.panel.hide()
        grow, keep = QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        self.setSizePolicy(*((keep, grow) if self._upright else (grow, keep)))

    def add_group(
        self, *widgets: QWidget, line: bool = True, yields: bool = False
    ) -> ControlGroup:
        """Add ``widgets`` as one group, with a ``line`` before it if not first.

        A group that ``yields`` goes to the panel before any that doesn't.
        """
        group = ControlGroup(widgets, line=line, upright=self._upright, yields=yields)
        group.move_to(self)
        self._groups.append(group)
        self._thickness = None
        return group

    def set_wanted(self, group: ControlGroup, *, wanted: bool) -> None:
        """Choose whether ``group`` applies now; call ``arrange`` afterwards."""
        group.wanted = wanted

    @property
    def shown_groups(self) -> list[ControlGroup]:
        """Return the groups that apply now, in the bar or its panel."""
        return [g for g in self._groups if g.wanted]

    @property
    def hidden_groups(self) -> list[ControlGroup]:
        """Return the groups that apply now but don't fit in the bar."""
        return list(self._hidden)

    # Size

    def thickness(self) -> int:
        """Return the room needed across the bar with every group in it.

        It counts groups that don't apply now, so the bar never changes size.
        """
        if self._thickness is None:
            sizes = [g.size_needed(line=False) for g in self._groups]
            sizes.append(self._size_of_more())
            self._thickness = max(self._across(size) for size in sizes)
        return self._thickness

    @override
    def sizeHint(self) -> QSize:
        """Ask for little length, so the bar never needs Qt's own overflow."""
        return self.minimumSizeHint()

    @override
    def minimumSizeHint(self) -> QSize:
        """Return room for the "more" button alone."""
        length = self._along(self._size_of_more())
        return self._sized(length, self.thickness())

    # Layout

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        """Move groups between the bar and the panel to fit the new length."""
        super().resizeEvent(event)
        self._arrange()

    @override
    def showEvent(self, event: QShowEvent) -> None:
        """Lay out once, when the row is first seen, however it was filled."""
        super().showEvent(event)
        self._arrange()

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        """Close the panel with its window, which ends the watch on the app."""
        super().hideEvent(event)
        self.close_panel()

    @override
    def event(self, event: QEvent) -> bool:
        """Lay out again when the look of the controls changes."""
        kind = event.type()
        if kind in RESIZING_EVENTS:
            self._forget_sizes()
        elif kind == QEvent.Type.LayoutRequest:
            self._arrange()
        return super().event(event)

    def arrange(self) -> None:
        """Lay out again after the groups that apply changed."""
        self._arrange()

    def _forget_sizes(self) -> None:
        """Measure every control again when it is next laid out."""
        self._thickness = None
        self._more_size = None
        for group in self._groups:
            group.forget_sizes()

    def _size_of_more(self) -> QSize:
        """Return the size of the "more" button."""
        if self._more_size is None:
            self._more_size = ControlGroup.size_of(self.more)
        return self._more_size

    def _arrange(self) -> None:
        """Place the groups that fit in the bar and the rest in the panel."""
        # Moving a group posts more layout events, and showing the row arranges it
        if self._arranging or not self.isVisible():
            return
        self._arranging = True
        try:
            for group in self._groups:
                if not group.wanted:
                    group.set_shown(shown=False)
            shown = self.shown_groups
            fitting = self._fitting(shown)
            self._hidden = [g for g in shown if g not in fitting]
            for group in shown:
                group.move_to(self if group in fitting else self.panel)
                group.set_shown(shown=True)
            end = self._place_line(fitting, QPoint(0, 0), self.thickness())
            size = self._size_of_more()
            if self.more.isHidden() == bool(self._hidden):
                self.more.setVisible(bool(self._hidden))
            self._mark_more()
            if self._upright:
                self.more.setGeometry(0, end, self.width(), size.height())
            else:
                left = self.width() - size.width()
                self.more.setGeometry(left, 0, size.width(), self.height())
            if not self._hidden:
                self.close_panel()
            elif self.is_open:
                self._place_panel()
        finally:
            self._arranging = False

    def _mark_more(self) -> None:
        """Light the button while the one choice made is behind it."""
        holds = self._closes_on_choice and any(
            button.isChecked()
            for group in self._hidden
            for button in group.widgets
            if isinstance(button, QToolButton)
        )
        if self.more.property("holdsChoice") != holds:
            self.more.setProperty("holdsChoice", holds)
            # Qt matches properties only when it polishes a widget
            self.more.style().unpolish(self.more)
            self.more.style().polish(self.more)

    def _fitting(self, shown: list[ControlGroup]) -> list[ControlGroup]:
        """Return those of ``shown`` that fit, beside the button if some don't."""
        room = self.height() if self._upright else self.width()
        if self._length(shown) <= room:
            return shown
        room -= self._along(self._size_of_more()) + SPACING
        fitting = list(shown)
        while fitting and self._length(fitting) > room:
            yielding = [g for g in fitting if g.yields]
            fitting.remove((yielding or fitting)[-1])
        return fitting

    @staticmethod
    def _has_line(groups: list[ControlGroup], index: int) -> bool:
        """Return True if a line goes before the group at ``index``.

        One always sets off what follows the groups that yield.
        """
        if index == 0:
            return False
        group, before = groups[index], groups[index - 1]
        return group.starts_section or before.yields != group.yields

    def _length(self, groups: list[ControlGroup]) -> int:
        """Return the length of ``groups`` laid end to end."""
        sizes = [
            g.size_needed(line=self._has_line(groups, index))
            for index, g in enumerate(groups)
        ]
        return sum(self._along(s) for s in sizes) + SPACING * max(0, len(sizes) - 1)

    def _place_line(self, groups: list[ControlGroup], at: QPoint, thick: int) -> int:
        """Lay ``groups`` end to end from ``at``; return where the next would go."""
        pos = at.y() if self._upright else at.x()
        for index, group in enumerate(groups):
            line = self._has_line(groups, index)
            start = QPoint(at.x(), pos) if self._upright else QPoint(pos, at.y())
            group.place(start, thick, line=line)
            pos += self._along(group.size_needed(line=line)) + SPACING
        return pos

    def _place_panel(self) -> None:
        """Size the panel to its groups and line it up with the bar's end."""
        window = self.window()
        start = self.mapTo(window, QPoint(0, 0))
        edge = 2 * (PANEL_PADDING + 1)
        thick = self.thickness()
        # It ends where the bar does, in more lines if need be
        room = start.x() + self.width() - PANEL_GAP
        if self._upright:
            room = self.more.geometry().bottom() + 1
        lines = self._wrapped(room - edge)
        length = 0
        for index, line in enumerate(lines):
            offset = PANEL_PADDING + 1 + index * (thick + SPACING)
            inset = PANEL_PADDING + 1
            at = QPoint(offset, inset) if self._upright else QPoint(inset, offset)
            length = max(length, self._place_line(line, at, thick) - SPACING - inset)
        across = len(lines) * (thick + SPACING) - SPACING + edge
        size = self._sized(length + edge, across)
        if self._upright:
            corner = QPoint(
                start.x() + self.width() + PANEL_GAP + 2,
                self.more.mapTo(window, self.more.rect().bottomLeft()).y()
                + 1
                - size.height(),
            )
        else:
            corner = QPoint(
                start.x() + self.width() - size.width(),
                start.y() + self.height() + PANEL_GAP + 2,
            )
        corner.setX(max(PANEL_GAP, corner.x()))
        corner.setY(max(PANEL_GAP, corner.y()))
        self.panel.setGeometry(QRect(corner, size))

    def _wrapped(self, room: int) -> list[list[ControlGroup]]:
        """Split the hidden groups into lines no longer than ``room``."""
        lines: list[list[ControlGroup]] = [[]]
        used = 0
        for group in self._hidden:
            line = self._has_line([*lines[-1], group], len(lines[-1]))
            length = self._along(group.size_needed(line=line)) + SPACING
            if lines[-1] and used + length - SPACING > room:
                lines.append([])
                used = 0
                length = self._along(group.size_needed(line=False)) + SPACING
            lines[-1].append(group)
            used += length
        return lines

    # The panel

    @property
    def is_open(self) -> bool:
        """True while the panel is showing."""
        return self.more.isChecked()

    def close_panel(self) -> bool:
        """Hide the panel; return True if it was open."""
        was_open = self.is_open
        self.more.setChecked(False)
        return was_open

    def _show_panel(self, on: bool) -> None:  # noqa: FBT001 — Qt signal payload
        """Open or close the panel as the button is switched."""
        app = QApplication.instance()
        if on:
            if self.panel.parentWidget() is not self.window():
                self.panel.setParent(self.window())
            self._place_panel()
            self.panel.show()
            self.panel.raise_()
            if app is not None:
                app.installEventFilter(self)
            return
        if app is not None:
            app.removeEventFilter(self)
        focus = QApplication.focusWidget()
        held_focus = focus is not None and self.panel.isAncestorOf(focus)
        self.panel.hide()
        if held_focus:
            self.focus_released.emit()

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Close the panel on Esc, or on a press outside it, which still acts."""
        kind = event.type()
        if (
            kind == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key() == Qt.Key.Key_Escape
            and isinstance(watched, QWidget)
            and watched.window() is self.window()
        ):
            self.close_panel()
            return True
        if (
            kind in (QEvent.Type.MouseButtonPress, QEvent.Type.TouchBegin)
            and isinstance(event, QPointerEvent)
            and isinstance(watched, QWidget)
            # In any editor, but not in color menus and font lists, which the
            # panel opens as windows of their own
            and isinstance(watched.window(), QMainWindow)
            and watched is not self.more
            # By place, since the window also gets presses the panel didn't use
            and not self._covers(event.points()[0].globalPosition().toPoint())
        ):
            self.close_panel()
        return False

    def _covers(self, at: QPoint) -> bool:
        """Return True if the global position ``at`` is on the panel."""
        return self.panel.rect().contains(self.panel.mapFromGlobal(at))

    def choice_made(self) -> None:
        """Close the panel after a choice, where one choice is all it is for."""
        if self._closes_on_choice:
            self.close_panel()

    # Orientation

    def _along(self, size: QSize) -> int:
        """Return ``size`` measured along the bar."""
        return size.height() if self._upright else size.width()

    def _across(self, size: QSize) -> int:
        """Return ``size`` measured across the bar."""
        return size.width() if self._upright else size.height()

    def _sized(self, along: int, across: int) -> QSize:
        """Return a size from measures along and across the bar."""
        return QSize(across, along) if self._upright else QSize(along, across)
