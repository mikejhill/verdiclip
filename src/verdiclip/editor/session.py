"""Widget-free editor state: document, history, selection, and tool styles."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from enum import StrEnum
from typing import cast

from verdiclip.document.annotations import (
    Annotation,
    EmojiMark,
    JsonValue,
    LabeledBox,
    TextNote,
)
from verdiclip.document.codec import AnnotationCodec
from verdiclip.document.commands import (
    AddAnnotations,
    RemoveAnnotations,
    ReorderAnnotations,
    ReplaceAnnotations,
    TransformImage,
)
from verdiclip.document.document import Document
from verdiclip.document.history import History
from verdiclip.document.rich_text import RichText, TextAttr
from verdiclip.document.style import HIGHLIGHT_YELLOW, TRANSPARENT, WHITE, Style
from verdiclip.document.transform import ImageTransform
from verdiclip.editor.emoji import DEFAULT_EMOJI, RecentEmojis, emoji_catalog
from verdiclip.exceptions import CodecError
from verdiclip.geometry import Point
from verdiclip.settings import EditorSettings

PASTE_OFFSET = 10.0
BRUSH_WIDTH = 20.0  # Covers a line of ordinary text in one stroke

type SelectionListener = Callable[[], None]
type StyleListener = Callable[["ToolId", Style], None]
type Fitter = Callable[[Annotation], Annotation]


class ToolId(StrEnum):
    """Every editor tool."""

    SELECT = "select"
    CROP = "crop"
    RECTANGLE = "rectangle"
    ELLIPSE = "ellipse"
    LINE = "line"
    ARROW = "arrow"
    TEXT = "text"
    COUNTER = "counter"
    HIGHLIGHT = "highlight"
    BRUSH_HIGHLIGHT = "brush_highlight"
    OBFUSCATE = "obfuscate"
    FREEHAND = "freehand"
    EMOJI = "emoji"


class Selection:
    """The set of selected annotation ids, in selection order."""

    def __init__(self) -> None:
        self._ids: list[str] = []
        self._listeners: list[SelectionListener] = []

    @property
    def ids(self) -> tuple[str, ...]:
        """Return the selected ids."""
        return tuple(self._ids)

    def __contains__(self, annotation_id: object) -> bool:
        """Return True if ``annotation_id`` is selected."""
        return annotation_id in self._ids

    def __len__(self) -> int:
        """Return the number of selected annotations."""
        return len(self._ids)

    def subscribe(self, listener: SelectionListener) -> None:
        """Call ``listener`` whenever the selection changes."""
        self._listeners.append(listener)

    def unsubscribe(self, listener: SelectionListener) -> None:
        """Release a view's listener without affecting the selection."""
        if listener in self._listeners:
            self._listeners.remove(listener)

    def set(self, ids: Iterable[str]) -> None:
        """Replace the selection."""
        new = list(dict.fromkeys(ids))
        if new != self._ids:
            self._ids = new
            self._notify()

    def toggle(self, annotation_id: str) -> None:
        """Add or remove one id."""
        if annotation_id in self._ids:
            self.set(i for i in self._ids if i != annotation_id)
        else:
            self.set([*self._ids, annotation_id])

    def clear(self) -> None:
        """Select nothing."""
        self.set([])

    def _notify(self) -> None:
        """Inform listeners."""
        for listener in list(self._listeners):
            listener()


class ToolStyles:
    """The style each tool uses for new annotations."""

    def __init__(
        self,
        settings: EditorSettings,
        remembered: Mapping[ToolId, Style] | None = None,
        on_change: StyleListener | None = None,
    ) -> None:
        base = Style(
            stroke=settings.stroke_color,
            fill=TRANSPARENT,
            width=settings.stroke_width,
            font_family=settings.font_family,
            font_size=settings.font_size,
        )
        self._styles: dict[ToolId, Style] = dict.fromkeys(ToolId, base)
        self._styles[ToolId.COUNTER] = replace(
            base, fill=settings.stroke_color, stroke=WHITE
        )
        self._styles[ToolId.TEXT] = replace(base, fill=WHITE)
        self._styles[ToolId.HIGHLIGHT] = replace(base, fill=HIGHLIGHT_YELLOW)
        self._styles[ToolId.BRUSH_HIGHLIGHT] = replace(
            base, fill=HIGHLIGHT_YELLOW, width=BRUSH_WIDTH
        )
        self._styles[ToolId.OBFUSCATE] = replace(base, width=12)
        self._styles.update(remembered or {})
        self._on_change = on_change

    def get(self, tool: ToolId) -> Style:
        """Return the style for ``tool``."""
        return self._styles[tool]

    def set(self, tool: ToolId, style: Style) -> None:
        """Set the style for ``tool`` and report it so it can be remembered."""
        if self._styles[tool] == style:
            return
        self._styles[tool] = style
        if self._on_change is not None:
            self._on_change(tool, style)


class EditorSession:
    """Everything an editor window edits, independent of widgets."""

    def __init__(  # noqa: PLR0913 - keyword-only options with defaults
        self,
        document: Document,
        settings: EditorSettings,
        *,
        remembered: Mapping[ToolId, Style] | None = None,
        on_style_change: StyleListener | None = None,
        emojis: RecentEmojis | None = None,
        delivered: bool = True,
    ) -> None:
        self._document = document
        self._history = History(document, delivered=delivered)
        self._selection = Selection()
        self._styles = ToolStyles(settings, remembered, on_style_change)
        self._emojis = emojis if emojis is not None else RecentEmojis()
        self._emoji: str | None = None  # Until first needed
        self._codec = AnnotationCodec()
        document.subscribe(self._prune_selection)

    @property
    def document(self) -> Document:
        """Return the document."""
        return self._document

    @property
    def history(self) -> History:
        """Return the undo history."""
        return self._history

    @property
    def selection(self) -> Selection:
        """Return the selection."""
        return self._selection

    @property
    def styles(self) -> ToolStyles:
        """Return per-tool styles."""
        return self._styles

    @property
    def emojis(self) -> RecentEmojis:
        """Return the emojis used lately, newest first."""
        return self._emojis

    def selected(self) -> list[Annotation]:
        """Return selected annotations in stacking order."""
        return [a for a in self._document.annotations if a.id in self._selection]

    # Selection-wide operations

    def select_all(self) -> None:
        """Select every visible annotation."""
        self._selection.set(a.id for a in self._document.visible_annotations)

    def transform_image(self, transform: ImageTransform) -> None:
        """Rotate, flip, or resize the whole image as one undo step."""
        self._history.execute(TransformImage(transform))

    def delete_selected(self) -> bool:
        """Remove the selection; return True if anything was removed."""
        ids = self._selection.ids
        if not ids:
            return False
        self._history.execute(RemoveAnnotations(ids))
        return True

    def nudge_selected(self, delta: Point) -> bool:
        """Move the selection by ``delta``; consecutive nudges are one undo step."""
        before = self.selected()
        if not before:
            return False
        after = [a.translated(delta) for a in before]
        self._history.execute(
            ReplaceAnnotations(before, after, "Move", merge_key="nudge")
        )
        return True

    def restyle_selected(
        self, change: Callable[[Style], Style], fit: Fitter | None = None
    ) -> bool:
        """Apply ``change`` to every selected annotation's style.

        ``fit`` re-measures annotations whose size follows their style, such
        as auto-fit text after a font change.
        """
        before = self.selected()
        after = [a.with_style(change(a.style)) for a in before]
        if fit is not None:
            after = [fit(a) for a in after]
        return self._replace_changed(before, after, "Change style")

    @property
    def emoji_to_place(self) -> str:
        """Return what the style bar shows: the selected emoji, or else the last chosen.

        Like a tool's style, a choice made in another editor since doesn't count.
        """
        first = next(iter(self.selected()), None)
        if isinstance(first, EmojiMark):
            return first.emoji
        if self._emoji is None:
            offered = (e for e in self._emojis.recent if emoji_catalog().offers(e))
            self._emoji = next(offered, DEFAULT_EMOJI)
        return self._emoji

    def choose_emoji(self, emoji: str) -> bool:
        """Place ``emoji`` from now on, and show it in the selected emoji marks."""
        self._emoji = emoji
        self._emojis.use(emoji)
        before = [a for a in self.selected() if isinstance(a, EmojiMark)]
        after = [a.with_emoji(emoji) for a in before]
        return self._replace_changed(before, after, "Change emoji")

    def format_selected(
        self, attr: TextAttr, *, on: bool, fit: Fitter | None = None
    ) -> bool:
        """Switch ``attr`` for all text of the selection, words included.

        Unlike a plain style change this also clears per-word overrides when
        the whole-text value already matches, so a bold word in plain text
        loses its bold.
        """
        before = self.selected()
        after: list[Annotation] = []
        for annotation in before:
            changed = annotation.with_style(
                replace(annotation.style, **{attr.value: on})
            )
            if isinstance(changed, (LabeledBox, TextNote)):
                spans = RichText.with_all(
                    changed.spans, len(changed.text), changed.style, attr, on=on
                )
                changed = replace(changed, spans=spans)
            after.append(fit(changed) if fit is not None else changed)
        return self._replace_changed(before, after, "Change style")

    def set_auto_fit(self, *, on: bool, fit: Fitter) -> bool:
        """Size selected text boxes to their text (``on``) or keep their size."""
        before = [a for a in self.selected() if isinstance(a, TextNote)]
        after = [fit(a.with_auto_fit(on=on)) for a in before]
        label = "Auto-fit text" if on else "Fix text size"
        return self._replace_changed(before, after, label)

    def restack_selected(self, *, forward: bool) -> bool:
        """Move the selection one step up (``forward``) or down the stack."""
        order = [a.id for a in self._document.annotations]
        new = order[::-1] if forward else list(order)
        selected = set(self._selection.ids)
        for i in range(1, len(new)):
            if new[i] in selected and new[i - 1] not in selected:
                new[i - 1], new[i] = new[i], new[i - 1]
        if forward:
            new.reverse()
        if new == order:
            return False
        label = "Bring forward" if forward else "Send backward"
        self._history.execute(ReorderAnnotations(order, new, label))
        return True

    def restack_selected_to_end(self, *, front: bool) -> bool:
        """Move the selection to the top (``front``) or bottom of the stack.

        Selected annotations keep their order relative to each other.
        """
        order = [a.id for a in self._document.annotations]
        selected = set(self._selection.ids)
        moved = [i for i in order if i in selected]
        rest = [i for i in order if i not in selected]
        new = rest + moved if front else moved + rest
        if new == order:
            return False
        label = "Bring to front" if front else "Send to back"
        self._history.execute(ReorderAnnotations(order, new, label))
        return True

    # Element clipboard

    def copy_selected(self) -> str | None:
        """Return the selection as JSON text, or None if nothing is selected."""
        selected = self.selected()
        if not selected:
            return None
        return json.dumps(self._codec.encode_many(selected))

    def paste(self, text: str) -> bool:
        """Add annotations from ``copy_selected`` text, offset and selected.

        Raises:
            CodecError: If ``text`` is not valid annotation JSON.
        """
        try:
            # json.loads only ever produces JSON-compatible values
            data = cast(JsonValue, json.loads(text))
        except json.JSONDecodeError as err:
            msg = f"Clipboard does not hold VerdiClip annotations: {err}"
            raise CodecError(msg) from err
        decoded = self._codec.decode_many(data)
        if not decoded:
            return False
        offset = Point(PASTE_OFFSET, PASTE_OFFSET)
        pasted = [a.with_new_id().translated(offset) for a in decoded]
        self._history.execute(AddAnnotations(pasted, "Paste"))
        self._selection.set(a.id for a in pasted)
        return True

    # Internals

    def _replace_changed(
        self, before: Sequence[Annotation], after: Sequence[Annotation], label: str
    ) -> bool:
        """Record the pairs that differ as one undo step; return True if any did."""
        changed = [(b, a) for b, a in zip(before, after, strict=True) if b != a]
        if not changed:
            return False
        self._history.execute(
            ReplaceAnnotations([b for b, _ in changed], [a for _, a in changed], label)
        )
        return True

    def _prune_selection(self) -> None:
        """Drop selected ids that are no longer in the document."""
        present = {a.id for a in self._document.annotations}
        if any(i not in present for i in self._selection.ids):
            self._selection.set(i for i in self._selection.ids if i in present)
