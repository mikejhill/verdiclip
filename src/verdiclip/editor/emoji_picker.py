"""The emoji button in the style bar and the picker it opens."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, override

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QIcon, QKeyEvent, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from verdiclip.design import set_role
from verdiclip.editor.chrome import ChromeStyle
from verdiclip.editor.emoji import EmojiCatalog, EmojiGroup, emoji_catalog
from verdiclip.render.emoji import EmojiArt

COLUMNS: Final = 9
ROWS: Final = 7
CELL: Final = 38
TOUCH_CELL: Final = 46
CELL_MARGIN: Final = 6
SCROLLBAR: Final = 14
TAB_ICON: Final = 20
PICKER_GAP: Final = 4
# Enough for a screenful of pictures, and some scrolling back
PICTURES_KEPT: Final = 400
EMOJI_TIP: Final = "Choose an emoji"
# What each tab shows: a name and the emoji on it. None is the recent ones.
TABS: Final[dict[EmojiGroup | None, tuple[str, str]]] = {
    None: ("Recent", "🕘"),
    EmojiGroup.SMILEYS: ("Smileys", "😀"),
    EmojiGroup.PEOPLE: ("People and hands", "👋"),
    EmojiGroup.ANIMALS: ("Animals and nature", "🐻"),
    EmojiGroup.FOOD: ("Food and drink", "🍔"),
    EmojiGroup.TRAVEL: ("Travel and places", "🚗"),
    EmojiGroup.ACTIVITIES: ("Activities", "⚽"),
    EmojiGroup.OBJECTS: ("Objects", "💡"),
    EmojiGroup.SYMBOLS: ("Symbols", "✅"),
    EmojiGroup.FLAGS: ("Flags", "🚩"),
}

type AnyIndex = QModelIndex | QPersistentModelIndex


def emoji_icon(art: EmojiArt, emoji: str, size: int, ratio: float) -> QIcon:
    """Return ``emoji`` as an icon of ``size``, sharp at the display ``ratio``."""
    pixmap = QPixmap(QSize(size, size) * ratio)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    art.paint(painter, QRectF(0, 0, size, size), emoji)
    painter.end()
    return QIcon(pixmap)


class EmojiModel(QAbstractListModel):
    """The emojis the grid shows now."""

    def __init__(self, catalog: EmojiCatalog, parent: QWidget) -> None:
        super().__init__(parent)
        self._catalog = catalog
        self._emojis: tuple[str, ...] = ()

    def show(self, emojis: Sequence[str]) -> None:
        """Show ``emojis``."""
        self.beginResetModel()
        self._emojis = tuple(emojis)
        self.endResetModel()

    @override
    def rowCount(self, parent: AnyIndex | None = None) -> int:
        """Return how many emojis there are."""
        return 0 if parent is not None and parent.isValid() else len(self._emojis)

    @override
    def data(self, index: AnyIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        """Return the emoji, or its name to hover over or read aloud."""
        if not index.isValid():
            return None
        emoji = self._emojis[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return emoji
        if role in (Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleTextRole):
            return self._catalog.name(emoji)
        return None


class EmojiDelegate(QStyledItemDelegate):
    """Draws each emoji just as it is placed in the image."""

    def __init__(self, art: EmojiArt, cell: int, parent: QWidget) -> None:
        super().__init__(parent)
        self._art = art
        self._cell = cell

    @override
    def sizeHint(self, option: QStyleOptionViewItem, index: AnyIndex) -> QSize:
        """Return the size of a cell."""
        del option, index
        return QSize(self._cell, self._cell)

    @override
    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: AnyIndex
    ) -> None:
        """Draw the emoji over a tint if it is hovered or current."""
        area = QRectF(option.rect)
        state = option.state
        palette: QPalette = option.palette
        chrome = ChromeStyle(palette)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        focused = state & QStyle.StateFlag.State_Selected
        if focused or state & QStyle.StateFlag.State_MouseOver:
            painter.setBrush(chrome.chosen)
            if focused:
                painter.setPen(chrome.accent)
            painter.drawRoundedRect(area.adjusted(1.5, 1.5, -1.5, -1.5), 6, 6)
        emoji = str(index.data(Qt.ItemDataRole.DisplayRole))
        margin = CELL_MARGIN
        self._art.paint(painter, area.adjusted(margin, margin, -margin, -margin), emoji)
        painter.restore()


class EmojiGrid(QListView):
    """A grid of emojis that hands typed letters to the search field."""

    chosen = Signal(str)
    typed = Signal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAccessibleName("Emojis")
        self.clicked.connect(self._choose)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Choose on Enter or Space, search on letters, and move on arrows."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._choose(self.currentIndex())
        elif event.text().isprintable() and event.text():
            self.typed.emit(event.text())
        else:
            super().keyPressEvent(event)

    def _choose(self, index: QModelIndex) -> None:
        """Report the emoji at ``index``, if there is one."""
        if index.isValid():
            self.chosen.emit(str(index.data(Qt.ItemDataRole.DisplayRole)))


class EmojiPicker(QFrame):
    """A popup to find an emoji by group or by words, and choose it."""

    chosen = Signal(str)

    def __init__(self, parent: QWidget, catalog: EmojiCatalog, cell: int) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("emojiPicker")
        self.setAccessibleName(EMOJI_TIP)
        self._catalog = catalog
        self._recent: tuple[str, ...] = ()
        self._art = EmojiArt(PICTURES_KEPT)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search emojis")
        self.search.setAccessibleName("Search emojis")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._refresh)
        self.search.returnPressed.connect(self._choose_first)
        self.tabs = QButtonGroup(self)
        self._groups = list(TABS)
        row = QHBoxLayout()
        row.setSpacing(0)
        for number, (name, emoji) in enumerate(TABS.values()):
            row.addWidget(self._tab(number, name, emoji))
        self.grid = EmojiGrid(self)
        self._model = EmojiModel(catalog, self)
        self.grid.setModel(self._model)
        self.grid.setItemDelegate(EmojiDelegate(self._art, cell, self))
        self.grid.setFixedSize(COLUMNS * cell + SCROLLBAR, ROWS * cell)
        self.grid.chosen.connect(self._choose)
        self.grid.typed.connect(self._type)
        self.grid.entered.connect(self._show_name)
        self.grid.selectionModel().currentChanged.connect(self._show_name)
        self.tabs.idClicked.connect(self._show_group)
        self.caption = QLabel()
        set_role(self.caption, "muted")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 6)
        layout.setSpacing(6)
        layout.addWidget(self.search)
        layout.addLayout(row)
        layout.addWidget(self.grid)
        layout.addWidget(self.caption)
        self.setStyleSheet(self._sheet())

    def open_at(self, at: QPoint, recent: Sequence[str]) -> None:
        """Open below ``at`` (global), or where it fits, ready to search."""
        self._recent = tuple(e for e in recent if self._catalog.offers(e))
        self.search.clear()
        # A few recent ones would leave the picker looking empty
        start = None if len(self._recent) >= COLUMNS else EmojiGroup.SMILEYS
        self.tabs.button(0).setEnabled(bool(self._recent))
        self.tabs.button(self._groups.index(start)).setChecked(True)
        self._refresh()
        self.adjustSize()
        room = (self.parentWidget() or self).screen().availableGeometry()
        x = min(at.x(), room.right() - self.width())
        y = min(at.y(), room.bottom() - self.height())
        self.move(max(x, room.left()), max(y, room.top()))
        self.show()
        self.search.setFocus()

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Move from the search field into the grid with the down key."""
        if event.key() == Qt.Key.Key_Down and self._model.rowCount():
            self.grid.setFocus()
            self.grid.setCurrentIndex(self._model.index(0))
            return
        super().keyPressEvent(event)

    def _tab(self, number: int, name: str, emoji: str) -> QToolButton:
        """Return the button for a group."""
        button = QToolButton()
        button.setCheckable(True)
        button.setIconSize(QSize(TAB_ICON, TAB_ICON))
        button.setIcon(emoji_icon(self._art, emoji, TAB_ICON, self.devicePixelRatioF()))
        button.setToolTip(name)
        button.setAccessibleName(name)
        self.tabs.addButton(button, number)
        return button

    def _show_group(self) -> None:
        """Show a group that was clicked, in place of any search."""
        if self.search.text():
            self.search.clear()  # Refreshes
        else:
            self._refresh()

    def _refresh(self) -> None:
        """Show what matches the search, or else the chosen group."""
        query = self.search.text().strip()
        group = self._groups[self.tabs.checkedId()]
        if query:
            shown: Sequence[str] = self._catalog.search(query)
        elif group is None:
            shown = self._recent
        else:
            shown = self._catalog.group(group)
        self._model.show(shown)
        self.grid.scrollToTop()
        self.caption.setText(
            "No emojis found" if query and not shown else TABS[group][0]
        )
        if query and shown:
            self._show_name(self._model.index(0))

    def _show_name(self, index: QModelIndex) -> None:
        """Say what the emoji at ``index`` is."""
        if index.isValid():
            name = str(index.data(Qt.ItemDataRole.ToolTipRole))
            self.caption.setText(name.capitalize())

    def _type(self, text: str) -> None:
        """Continue the search with letters typed over the grid."""
        self.search.setFocus()
        self.search.insert(text)

    def _choose_first(self) -> None:
        """Choose the best match when Enter ends a search."""
        if self.search.text().strip() and self._model.rowCount():
            self._choose(str(self._model.index(0).data()))

    def _choose(self, emoji: str) -> None:
        """Close and report ``emoji``."""
        self.close()
        self.chosen.emit(emoji)

    def _sheet(self) -> str:
        """Return the look: the card of a menu, with a field and tabs on it."""
        palette = self.palette()
        chrome = ChromeStyle(palette)
        card = palette.color(QPalette.ColorRole.AlternateBase).name()
        field = palette.color(QPalette.ColorRole.Base).name()
        line = chrome.area_line.name()
        accent, tint = chrome.accent.name(), chrome.chosen
        chosen = f"rgba({tint.red()}, {tint.green()}, {tint.blue()}, {tint.alphaF()})"
        return (
            f"QFrame#emojiPicker {{ background: {card}; border: 1px solid {line}; }}"
            f"QLineEdit {{ background: {field}; border: 1px solid {line};"
            " border-radius: 6px; padding: 5px 8px; }"
            f"QLineEdit:focus {{ border-color: {accent}; }}"
            f"QListView {{ background: {card}; }}"
            "QToolButton { border: none; border-radius: 6px; padding: 6px; }"
            f"QToolButton:hover, QToolButton:checked {{ background: {chosen}; }}"
        )


class EmojiButton(QToolButton):
    """Shows the emoji to place, or the selected one, and opens the picker."""

    emoji_chosen = Signal(str)

    def __init__(self, *, large: bool = False) -> None:
        super().__init__()
        self._cell = TOUCH_CELL if large else CELL
        self._art = EmojiArt()
        self._emoji = ""
        self._recent: tuple[str, ...] = ()
        self.picker: EmojiPicker | None = None
        self.setToolTip(EMOJI_TIP)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # As toolbars do
        self.clicked.connect(self.open_picker)

    def show_emoji(self, emoji: str, recent: Sequence[str]) -> None:
        """Show ``emoji``; the picker starts with ``recent``."""
        self._recent = tuple(recent)
        if emoji == self._emoji:
            return
        self._emoji = emoji
        size = self.iconSize().width()
        self.setIcon(emoji_icon(self._art, emoji, size, self.devicePixelRatioF()))
        self.setAccessibleName(f"{EMOJI_TIP}: {emoji_catalog().name(emoji)}")

    def open_picker(self) -> None:
        """Open the picker under the button, or at the bar's end if it is hidden."""
        # Made anew each time, so it follows the theme
        if self.picker is not None:
            self.picker.deleteLater()
        self.picker = EmojiPicker(self, emoji_catalog(), self._cell)
        self.picker.chosen.connect(self.emoji_chosen)
        corner = self.rect().bottomLeft() + QPoint(0, PICKER_GAP)
        self.picker.open_at(self.mapToGlobal(corner), self._recent)
