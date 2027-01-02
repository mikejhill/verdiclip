"""Finding emojis and remembering the ones used."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from verdiclip.document.annotations import EmojiMark
from verdiclip.editor.emoji import (
    DEFAULT_EMOJI,
    MAX_FOUND,
    MAX_RECENT,
    EmojiCatalog,
    EmojiGroup,
    RecentEmojis,
)


@pytest.fixture(scope="module")
def catalog() -> EmojiCatalog:
    """The bundled catalog, whatever this system can draw."""
    return EmojiCatalog.load(lambda _: True)


class TestCatalog:
    """The bundled emojis."""

    def test_every_group_has_emojis(self, catalog: EmojiCatalog) -> None:
        """Each tab of the picker has something to show."""
        assert all(len(catalog.group(group)) >= 5 for group in EmojiGroup)
        assert catalog.group(EmojiGroup.SMILEYS)[0] == "😀"

    def test_leaves_out_what_the_system_cannot_draw(self) -> None:
        """Only drawable emojis are offered."""
        catalog = EmojiCatalog.load(lambda text: text == "🔥")

        assert [e for g in EmojiGroup for e in catalog.group(g)] == ["🔥"]
        assert catalog.search("fire")[0] == "🔥"
        assert catalog.search("grinning") == []

    @pytest.mark.parametrize(
        ("query", "first"),
        [("fire", "🔥"), ("Thumbs-UP", "👍️"), ("red heart", "❤️"), ("check mark", "✔️")],
    )
    def test_the_emoji_named_exactly_comes_first(
        self, catalog: EmojiCatalog, query: str, first: str
    ) -> None:
        """Enter then chooses what was typed."""
        assert catalog.search(query)[0].strip("\ufe0f") == first.strip("\ufe0f")

    def test_finds_by_keyword_after_names(self, catalog: EmojiCatalog) -> None:
        """Words that aren't in any name still find something."""
        found = catalog.search("lol")

        assert "😂" in found
        assert "lol" not in catalog.name("😂")

    def test_every_word_must_match(self, catalog: EmojiCatalog) -> None:
        """More words narrow the search; none finds nothing."""
        assert set(catalog.search("cat face")) < set(catalog.search("cat"))
        assert catalog.search("cat zzz") == []
        assert catalog.search("  ") == []

    def test_every_emoji_can_be_placed(self, catalog: EmojiCatalog) -> None:
        """The check for one emoji lets each of them through."""
        offered = [e for g in EmojiGroup for e in catalog.group(g)]

        assert len(offered) > 1500
        assert [e for e in offered if not EmojiMark.accepts(e)] == []

    def test_asks_the_font_only_about_what_it_shows(self) -> None:
        """Asking about every emoji would hold up the first editor."""
        asked: list[str] = []

        def drawable(text: str) -> bool:
            asked.append(text)
            return True

        catalog = EmojiCatalog.load(drawable)
        assert catalog.name("🔥") == "fire"
        assert asked == []

        first = catalog.group(EmojiGroup.FLAGS)
        catalog.group(EmojiGroup.FLAGS)
        assert asked == first
        assert len(catalog.search("a")) == MAX_FOUND


class TestRecent:
    """The emojis used lately."""

    def test_newest_first_without_repeats(self) -> None:
        """Using one again moves it to the front."""
        recent = RecentEmojis()
        assert recent.current == DEFAULT_EMOJI

        for emoji in ("🔥", "😀", "🔥", "🔥"):
            recent.use(emoji)

        assert recent.recent == ("🔥", "😀")
        assert recent.current == "🔥"

    def test_keeps_a_limited_number(self, catalog: EmojiCatalog) -> None:
        """The oldest make room."""
        recent = RecentEmojis()
        used = catalog.group(EmojiGroup.ANIMALS)[: MAX_RECENT + 3]
        for emoji in used:
            recent.use(emoji)

        assert recent.recent == tuple(reversed(used))[:MAX_RECENT]

    def test_survives_a_restart(self, tmp_path: Path) -> None:
        """A new app run starts with the same emojis."""
        path = tmp_path / "new" / "emojis.json"
        first = RecentEmojis(path)
        first.use("😀")
        first.use("🔥")

        assert RecentEmojis(path).recent == ("🔥", "😀")

    @pytest.mark.parametrize(
        ("stored", "expected"),
        [
            ("not json", ()),
            ("{}", ()),
            (json.dumps(["🔥", 3, "hello", "", "🔥", "😀"]), ("🔥", "😀")),
        ],
    )
    def test_ignores_bad_data(
        self, tmp_path: Path, stored: str, expected: tuple[str, ...]
    ) -> None:
        """A damaged file never stops the editor."""
        path = tmp_path / "emojis.json"
        path.write_text(stored, encoding="utf-8")

        assert RecentEmojis(path).recent == expected

    def test_failing_to_store_is_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The choice still counts for this run."""
        blocker = tmp_path / "file"
        blocker.write_text("")
        recent = RecentEmojis(blocker / "emojis.json")

        with caplog.at_level(logging.WARNING):
            recent.use("🔥")

        assert recent.current == "🔥"
        assert "Could not remember emojis" in caplog.text
