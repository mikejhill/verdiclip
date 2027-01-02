"""Toolbar for the stroke, fill, width, and font of annotations."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Final, NamedTuple, override

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QFont,
    QIcon,
    QMoveEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QColorDialog,
    QFontComboBox,
    QLabel,
    QMenu,
    QSizePolicy,
    QSpinBox,
    QToolBar,
    QToolButton,
    QWidget,
)

from verdiclip.document.annotations import AnnotationKind
from verdiclip.document.rich_text import TextAttr, TextFormat
from verdiclip.document.style import TRANSPARENT, Color, HAlign, Style, VAlign
from verdiclip.editor.emoji_picker import EmojiButton
from verdiclip.editor.icons import IconFactory, cached_pixmap
from verdiclip.editor.overflow import ControlGroup, OverflowRow
from verdiclip.editor.session import ToolId
from verdiclip.render.renderer import QtConvert

# By name, so the menu reads (and is read aloud) as colors rather than codes
PALETTE_NAMES: Final = (
    "Red",
    "Orange",
    "Yellow",
    "Green",
    "Blue",
    "Purple",
    "Black",
    "Gray",
    "White",
)
PALETTE: Final = (
    Color(0xE5, 0x1C, 0x23),
    Color(0xFF, 0x98, 0x00),
    Color(0xFF, 0xEB, 0x3B),
    Color(0x4C, 0xAF, 0x50),
    Color(0x21, 0x96, 0xF3),
    Color(0x9C, 0x27, 0xB0),
    Color(0x00, 0x00, 0x00),
    Color(0x75, 0x75, 0x75),
    Color(0xFF, 0xFF, 0xFF),
)
# Room around the icon that says what a number is
GLYPH_MARGINS: Final = (4, 0, 2, 0)
# Icon size of a plain color swatch
SWATCH_SIZE: Final = 18
# Icon size in the style bar: some icons hold a glyph and a color under it
GLYPH_SIZE: Final = 22
# What a number field needs beside its digits: its padding, frame, and arrows
NUMBER_FRAME: Final = 38
MAX_TYPED_SIZE: Final = 999
# Room for most font names, while the other options still fit
FONT_WIDTH: Final = 120


class StyleField(StrEnum):
    """A style property the bar can show."""

    STROKE = "stroke"
    FILL = "fill"
    OUTLINE = "outline"
    WIDTH = "width"
    FONT = "font"
    SHADOW = "shadow"
    EMOJI = "emoji"
    AUTO_FIT = "auto_fit"
    ALIGN = "align"


class FieldName(NamedTuple):
    """What a field sets for a tool: an ``IconFactory`` glyph and a tooltip."""

    glyph: str
    text: str


@dataclass(frozen=True, slots=True)
class FieldLabels:
    """Which fields a tool uses and what to call them."""

    stroke: FieldName | None = None
    fill: FieldName | None = None
    outline: FieldName | None = None
    width: FieldName | None = None
    font: bool = False
    shadow: bool = False
    emoji: bool = False

    @property
    def fields(self) -> frozenset[StyleField]:
        """Return the fields with a name."""
        shown = {
            StyleField.STROKE: bool(self.stroke),
            StyleField.FILL: bool(self.fill),
            StyleField.OUTLINE: bool(self.outline),
            StyleField.WIDTH: bool(self.width),
            StyleField.FONT: self.font,
            StyleField.SHADOW: self.shadow,
            StyleField.EMOJI: self.emoji,
        }
        return frozenset(f for f, visible in shown.items() if visible)


_LINE_WIDTH: Final = FieldName("width", "Line width in pixels")
_LABELED: Final = FieldLabels(
    stroke=FieldName("line", "Line and text color"),
    fill=FieldName("fill", "Fill color"),
    width=_LINE_WIDTH,
    font=True,
)
_RECTANGLE: Final = replace(_LABELED, shadow=True)
_LINE: Final = FieldLabels(stroke=FieldName("line", "Line color"), width=_LINE_WIDTH)
FIELD_LAYOUT: Final[dict[str, FieldLabels]] = {
    ToolId.SELECT: FieldLabels(),
    ToolId.CROP: FieldLabels(),
    ToolId.RECTANGLE: _RECTANGLE,
    ToolId.ELLIPSE: _LABELED,
    ToolId.LINE: _LINE,
    ToolId.ARROW: _LINE,
    ToolId.FREEHAND: _LINE,
    ToolId.TEXT: FieldLabels(
        stroke=FieldName("letter", "Text color"),
        fill=FieldName("fill", "Background color"),
        outline=FieldName("outline", "Outline color"),
        width=FieldName("width", "Outline width in pixels"),
        font=True,
        shadow=True,
    ),
    ToolId.COUNTER: FieldLabels(
        stroke=FieldName("letter", "Number color"),
        fill=FieldName("fill", "Circle color"),
        font=True,
    ),
    ToolId.HIGHLIGHT: FieldLabels(fill=FieldName("marker", "Highlight color")),
    ToolId.BRUSH_HIGHLIGHT: FieldLabels(
        fill=FieldName("marker", "Highlight color"),
        width=FieldName("width", "Brush width in pixels"),
    ),
    ToolId.OBFUSCATE: FieldLabels(width=FieldName("pixels", "Pixel size")),
    ToolId.EMOJI: FieldLabels(emoji=True),
}


class ColorButton(QToolButton):
    """A button showing a color, with a menu of colors.

    It shows a plain swatch until ``set_name`` says what the color is for.
    """

    color_chosen = Signal(object)  # Color

    def __init__(self, *, allow_none: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = TRANSPARENT
        self._icons: IconFactory | None = None
        self._glyph = ""
        self._allow_none = allow_none
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setIconSize(QSize(SWATCH_SIZE, SWATCH_SIZE))
        menu = QMenu(self)
        menu.aboutToShow.connect(self._fill_menu)
        self.setMenu(menu)

    @property
    def color(self) -> Color:
        """Return the color shown."""
        return self._color

    def set_color(self, color: Color) -> None:
        """Show ``color`` without emitting."""
        self._color = color
        self._redraw()

    def set_icons(self, icons: IconFactory) -> None:
        """Draw the glyph with ``icons`` (called on theme changes)."""
        self._icons = icons
        self._redraw()

    def set_name(self, name: FieldName) -> None:
        """Say what the color is for, by glyph and tooltip."""
        self._glyph = name.glyph
        self.setToolTip(name.text)
        self.setAccessibleName(name.text)
        self._redraw()

    def _redraw(self) -> None:
        """Show the color, under the glyph for what it is for if there is one."""
        if self._icons is None or not self._glyph:
            self.setIcon(self.swatch(self._color))
            return
        none = self._color.is_transparent
        shown = None if none else QtConvert.color(self._color)
        self.setIcon(self._icons.color(self._glyph, shown))

    @staticmethod
    def swatch(color: Color) -> QIcon:
        """Return a rounded icon of ``color`` (diagonal slash for none)."""
        none = color.is_transparent
        fill = QColor(Qt.GlobalColor.white) if none else QtConvert.color(color)
        size = 2 * SWATCH_SIZE

        def draw(painter: QPainter) -> None:
            painter.setPen(QPen(QColor(128, 136, 133), 2))
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(2, 2, size - 4, size - 4), 9, 9)
            if none:
                painter.setPen(QPen(QColor(220, 0, 0), 3))
                painter.drawLine(7, size - 7, size - 7, 7)

        name = "none" if none else f"{fill.rgba():08x}"
        return QIcon(cached_pixmap(f"swatch-{name}", size, draw))

    def _fill_menu(self) -> None:
        """List the palette, the first time the menu opens."""
        menu = self.menu()
        if menu.actions():
            return
        if self._allow_none:
            none = menu.addAction(self.swatch(TRANSPARENT), "None")
            none.triggered.connect(lambda: self._choose(TRANSPARENT))
        for name, color in zip(PALETTE_NAMES, PALETTE, strict=True):
            action = menu.addAction(self.swatch(color), name)
            action.triggered.connect(lambda _=False, c=color: self._choose(c))
        menu.addSeparator()
        more = menu.addAction("More colors…")
        more.triggered.connect(self._pick_custom)

    def _pick_custom(self) -> None:
        """Choose any color, including transparency."""
        chosen = QColorDialog.getColor(
            QtConvert.color(self._color),
            self,
            "Choose color",
            QColorDialog.ColorDialogOption.ShowAlphaChannel,
        )
        if chosen.isValid():
            self._choose(
                Color(chosen.red(), chosen.green(), chosen.blue(), chosen.alpha())
            )

    def _choose(self, color: Color) -> None:
        """Show and emit ``color``."""
        self.set_color(color)
        self.color_chosen.emit(color)


class TextFit(StrEnum):
    """How the selected text box is sized, which decides the text-only controls."""

    NONE = "none"  # No text box selected: hide them
    AUTO = "auto"  # Sized to its text: offer fixing the size
    FIXED = "fixed"  # Sized by the user: offer alignment and auto-fit


_H_ALIGN_ICONS: Final = {
    HAlign.LEFT: ("align_left", "Align left"),
    HAlign.CENTER: ("align_center", "Center horizontally"),
    HAlign.RIGHT: ("align_right", "Align right"),
}
_V_ALIGN_ICONS: Final = {
    VAlign.TOP: ("align_top", "Align top"),
    VAlign.MIDDLE: ("align_middle", "Center vertically"),
    VAlign.BOTTOM: ("align_bottom", "Align bottom"),
}


class StyleBar(QToolBar):
    """Edits the style of the selection, or of the active tool when none.

    Commands for the whole image come first, whatever the tool.
    """

    style_changed = Signal(object)  # Callable[[Style], Style]
    format_toggled = Signal(object, bool)  # TextAttr, on
    auto_fit_toggled = Signal(bool)
    emoji_chosen = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        target: int = 0,
        commands: Iterable[Iterable[QAction]] = (),
    ) -> None:
        super().__init__("Style", parent)
        self.setMovable(False)
        self.setIconSize(QSize(GLYPH_SIZE, GLYPH_SIZE))
        self._updating = False
        self._stroke = ColorButton(allow_none=False)
        self._fill = ColorButton(allow_none=True)
        self._outline = ColorButton(allow_none=True)
        for button in (self._stroke, self._fill, self._outline):
            button.setIconSize(self.iconSize())
        self.emoji = EmojiButton(large=bool(target))
        self.emoji.setIconSize(self.iconSize())
        self.emoji.emoji_chosen.connect(self.emoji_chosen)
        self._width_glyph = QLabel()  # Says what the number beside it is
        self._width_glyph.setContentsMargins(*GLYPH_MARGINS)
        self._width_name = _LINE_WIDTH
        self._width = QSpinBox()
        self._width.setRange(1, 60)
        self._font = QFontComboBox()
        self._font.setMaximumWidth(FONT_WIDTH)
        # As high as the number fields beside it
        policy = self._font.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Policy.Preferred)
        self._font.setSizePolicy(policy)
        self._font.setToolTip("Font")
        self._font_size = QSpinBox()
        self._font_size.setRange(6, MAX_TYPED_SIZE)
        self._font_size.setToolTip("Font size")
        for field in (self._width, self._font, self._font_size):
            field.setMinimumSize(target, target)
        for number in (self._width, self._font_size):
            digits = number.fontMetrics().horizontalAdvance("0000")
            number.setFixedWidth(max(target, digits + NUMBER_FRAME))
        self._bold = QAction("B", self)
        self._italic = QAction("I", self)
        self._underline = QAction("U", self)
        self._formats = {
            TextAttr.BOLD: self._bold,
            TextAttr.ITALIC: self._italic,
            TextAttr.UNDERLINE: self._underline,
        }
        self._shadow = QAction("Shadow", self)
        self._auto_fit = QAction("Auto-fit", self)
        self._h_align = {
            h: QAction(tip, self) for h, (_, tip) in _H_ALIGN_ICONS.items()
        }
        self._v_align = {
            v: QAction(tip, self) for v, (_, tip) in _V_ALIGN_ICONS.items()
        }
        self.row = OverflowRow()
        self._groups: dict[StyleField, list[ControlGroup]] = {}
        self.addWidget(self.row)
        for actions in commands:
            self.row.add_group(*self._buttons(actions), yields=True)
        self._build()
        self.set_icons(IconFactory(self.palette().windowText().color()))
        self.show_for(FieldLabels(), Style())

    @override
    def moveEvent(self, event: QMoveEvent) -> None:
        """Take the open panel along when the row changes width."""
        super().moveEvent(event)
        self.row.arrange()

    def set_icons(self, icons: IconFactory) -> None:
        """Draw every icon with ``icons`` (called on theme changes)."""
        self._icons = icons
        for button in (self._stroke, self._fill, self._outline):
            button.set_icons(icons)
        self._show_width_name(self._width_name)
        self._shadow.setIcon(icons.style("shadow"))
        self._auto_fit.setIcon(icons.style("auto_fit"))
        for h, action in self._h_align.items():
            action.setIcon(icons.style(_H_ALIGN_ICONS[h][0]))
        for v, action in self._v_align.items():
            action.setIcon(icons.style(_V_ALIGN_ICONS[v][0]))

    def show_for(
        self, labels: FieldLabels, style: Style, fit: TextFit = TextFit.NONE
    ) -> None:
        """Show the fields in ``labels`` populated from ``style``.

        ``fit`` adds the auto-fit toggle for a selected text box, and the
        alignment buttons when that box has a fixed size.
        """
        self._updating = True
        try:
            fields = set(labels.fields)
            if fit is not TextFit.NONE:
                fields.add(StyleField.AUTO_FIT)
            if fit is TextFit.FIXED:
                fields.add(StyleField.ALIGN)
            for field, groups in self._groups.items():
                for group in groups:
                    self.row.set_wanted(group, wanted=field in fields)
            for button, name in (
                (self._stroke, labels.stroke),
                (self._fill, labels.fill),
                (self._outline, labels.outline),
            ):
                if name is not None:
                    button.set_name(name)
            if labels.width is not None:
                self._show_width_name(labels.width)
            self._stroke.set_color(style.stroke)
            self._fill.set_color(style.fill)
            self._outline.set_color(style.outline)
            self._shadow.setChecked(style.shadow)
            self._auto_fit.setChecked(fit is TextFit.AUTO)
            self._h_align[style.h_align].setChecked(True)
            self._v_align[style.v_align].setChecked(True)
            self._width.setValue(round(style.width))
            self._font.setCurrentFont(QFont(style.font_family))
            # A counter can be dragged past any size worth typing
            self._font_size.setMaximum(max(MAX_TYPED_SIZE, style.font_size))
            self._font_size.setValue(style.font_size)
            self.show_text_format(TextFormat.of(style))
        finally:
            self._updating = False
        self.row.arrange()

    def _show_width_name(self, name: FieldName) -> None:
        """Say what the width field sets, by glyph and tooltip."""
        self._width_name = name
        glyph = self._icons.style(name.glyph)
        self._width_glyph.setPixmap(
            glyph.pixmap(self.iconSize(), self.devicePixelRatioF())
        )
        for widget in (self._width_glyph, self._width):
            widget.setToolTip(name.text)
        self._width.setAccessibleName(name.text)

    def show_text_format(self, fmt: TextFormat) -> None:
        """Check B, I, and U as ``fmt`` has them (the words being typed)."""
        updating = self._updating
        self._updating = True
        try:
            for attr, action in self._formats.items():
                action.setChecked(fmt.get(attr))
        finally:
            self._updating = updating

    # Building

    def _build(self) -> None:
        """Add widgets and wire their edits."""
        self._group(StyleField.EMOJI, self.emoji)
        self._group(StyleField.STROKE, self._stroke)
        self._group(StyleField.FILL, self._fill, line=False)
        self._group(StyleField.OUTLINE, self._outline, line=False)
        self._group(StyleField.WIDTH, self._width_glyph, self._width)
        self._group(StyleField.FONT, self._font, self._font_size)
        # While typing, these format the selected words; otherwise all the text
        tips = {
            TextAttr.BOLD: "Bold (Ctrl+B)",
            TextAttr.ITALIC: "Italic (Ctrl+I)",
            TextAttr.UNDERLINE: "Underline (Ctrl+U)",
        }
        for attr, action in self._formats.items():
            font = QFont()
            font.setBold(attr is TextAttr.BOLD)
            font.setItalic(attr is TextAttr.ITALIC)
            font.setUnderline(attr is TextAttr.UNDERLINE)
            action.setFont(font)
            action.setCheckable(True)
            action.setToolTip(tips[attr])
            action.toggled.connect(lambda on, attr=attr: self._emit_format(attr, on=on))
        formats = self._buttons(self._formats.values())
        self._groups[StyleField.FONT].append(self.row.add_group(*formats, line=False))
        self._toggle(StyleField.SHADOW, self._shadow, "Drop shadow")
        self._toggle(StyleField.AUTO_FIT, self._auto_fit, "Size the box to its text")
        self._groups[StyleField.ALIGN] = [
            self._choices(self._h_align),
            self._choices(self._v_align),
        ]
        self._outline.color_chosen.connect(
            lambda c: self._emit(lambda s: replace(s, outline=c))
        )
        self._shadow.toggled.connect(
            lambda on: self._emit(lambda s: replace(s, shadow=on))
        )
        self._auto_fit.toggled.connect(self._emit_auto_fit)
        for h, action in self._h_align.items():
            action.triggered.connect(
                lambda _=False, h=h: self._emit(lambda s: replace(s, h_align=h))
            )
        for v, action in self._v_align.items():
            action.triggered.connect(
                lambda _=False, v=v: self._emit(lambda s: replace(s, v_align=v))
            )
        self._stroke.color_chosen.connect(
            lambda c: self._emit(lambda s: replace(s, stroke=c))
        )
        self._fill.color_chosen.connect(
            lambda c: self._emit(lambda s: replace(s, fill=c))
        )
        self._width.valueChanged.connect(
            lambda v: self._emit(lambda s: replace(s, width=float(v)))
        )
        self._font.currentFontChanged.connect(
            lambda f: self._emit(lambda s: replace(s, font_family=f.family()))
        )
        self._font_size.valueChanged.connect(
            lambda v: self._emit(lambda s: replace(s, font_size=v))
        )

    def _group(self, field: StyleField, *widgets: QWidget, line: bool = True) -> None:
        """Add ``widgets`` as the group shown for ``field``."""
        self._groups[field] = [self.row.add_group(*widgets, line=line)]

    def _toggle(self, field: StyleField, action: QAction, tip: str) -> None:
        """Add a checkable icon ``action`` shown for ``field``."""
        action.setCheckable(True)
        action.setToolTip(tip)
        self._group(field, *self._buttons([action]))

    def _choices(
        self, choices: Mapping[HAlign, QAction] | Mapping[VAlign, QAction]
    ) -> ControlGroup:
        """Add ``choices`` as one exclusive group and return it."""
        exclusive = QActionGroup(self)
        for action in choices.values():
            action.setCheckable(True)
            exclusive.addAction(action)
        return self.row.add_group(*self._buttons(choices.values()))

    def _buttons(self, actions: Iterable[QAction]) -> list[QToolButton]:
        """Return a button for each of ``actions``."""
        buttons: list[QToolButton] = []
        for action in actions:
            button = QToolButton()
            button.setDefaultAction(action)
            button.setIconSize(self.iconSize())
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # As toolbars do
            buttons.append(button)
        return buttons

    def _emit_auto_fit(self, on: bool) -> None:  # noqa: FBT001 — Qt signal payload
        """Report an auto-fit toggle unless the bar is being populated."""
        if not self._updating:
            self.auto_fit_toggled.emit(on)

    def _emit_format(self, attr: TextAttr, *, on: bool) -> None:
        """Report a bold, italic, or underline toggle unless being populated."""
        if not self._updating:
            self.format_toggled.emit(attr, on)

    def _emit(self, change: object) -> None:
        """Emit a style change unless the bar is being populated."""
        if not self._updating:
            self.style_changed.emit(change)


KIND_TOOLS: Final[dict[AnnotationKind, ToolId]] = {
    kind: ToolId(kind.value) for kind in AnnotationKind
}
