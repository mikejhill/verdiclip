"""The emojis to choose from, and the ones chosen lately."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import IntEnum
from functools import cache
from itertools import islice
from pathlib import Path
from typing import Final, Self

from verdiclip.document.annotations import EmojiMark
from verdiclip.render.emoji import EmojiArt

logger = logging.getLogger(__name__)

CATALOG: Final = Path(__file__).parents[1] / "assets" / "emoji" / "emoji.tsv"
DEFAULT_EMOJI: Final = "👍"
MAX_RECENT: Final = 27
MAX_FOUND: Final = 180  # As many as anyone looks through


class EmojiGroup(IntEnum):
    """The catalog's groups, by the numbers it uses."""

    SMILEYS = 0
    PEOPLE = 1
    ANIMALS = 3
    FOOD = 4
    TRAVEL = 5
    ACTIVITIES = 6
    OBJECTS = 7
    SYMBOLS = 8
    FLAGS = 9


@dataclass(frozen=True, slots=True)
class Emoji:
    """An emoji with the words it is found by."""

    text: str
    name: str
    group: EmojiGroup
    keywords: str

    def matches(self, words: Iterable[str]) -> bool:
        """Return True if each of ``words`` starts a word of the name or keywords."""
        known = f"{self.name} {self.keywords}".casefold().replace("-", " ").split()
        return all(any(k.startswith(word) for k in known) for word in words)


class EmojiCatalog:
    """Every emoji the picker offers, in the usual order.

    Asking the font about all of them takes over half a second on Windows, so
    each is asked about when it is first about to be shown.
    """

    def __init__(
        self, emojis: Iterable[Emoji], drawable: Callable[[str], bool]
    ) -> None:
        self._emojis = tuple(emojis)
        self._drawable = cache(drawable)
        self._names = {e.text: e.name for e in self._emojis}

    @classmethod
    def load(cls, drawable: Callable[[str], bool]) -> Self:
        """Read the bundled catalog, to offer only ``drawable`` emojis from."""
        emojis: list[Emoji] = []
        for line in CATALOG.read_text(encoding="utf-8").splitlines():
            group, text, name, keywords = line.split("\t")
            emojis.append(Emoji(text, name, EmojiGroup(int(group)), keywords))
        return cls(emojis, drawable)

    def name(self, text: str) -> str:
        """Return the name of ``text``, or nothing if it isn't in the catalog."""
        return self._names.get(text, "")

    def group(self, group: EmojiGroup) -> list[str]:
        """Return the emojis of ``group``."""
        return [
            e.text for e in self._emojis if e.group is group and self._drawable(e.text)
        ]

    def search(self, query: str) -> list[str]:
        """Return the emojis that match every word of ``query``, best first.

        The one named exactly that leads, then those whose names have the words.
        """
        words = query.casefold().replace("-", " ").split()
        if not words:
            return []
        name = " ".join(words)
        found = [e for e in self._emojis if e.matches(words)]
        found.sort(key=lambda e: (e.name != name, any(w not in e.name for w in words)))
        shown = (e.text for e in found if self._drawable(e.text))
        return list(islice(shown, MAX_FOUND))


class RecentEmojis:
    """The emojis used lately, newest first; the newest is the one to place.

    Editors share one of these, kept in ``path`` across restarts if given.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._recent: tuple[str, ...] = self._read()

    @property
    def recent(self) -> tuple[str, ...]:
        """Return the emojis used lately, newest first."""
        return self._recent

    @property
    def current(self) -> str:
        """Return the emoji the tool places."""
        return self._recent[0] if self._recent else DEFAULT_EMOJI

    def use(self, emoji: str) -> None:
        """Make ``emoji`` the newest."""
        if self._recent[:1] == (emoji,):
            return
        rest = (e for e in self._recent if e != emoji)
        self._recent = (emoji, *rest)[:MAX_RECENT]
        self._write()

    def _read(self) -> tuple[str, ...]:
        """Return the stored emojis, or none if missing or unreadable."""
        if self._path is None or not self._path.exists():
            return ()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            logger.warning("Ignoring unreadable emojis %s: %s", self._path, err)
            return ()
        if not isinstance(data, list):
            return ()
        valid = [e for e in data if isinstance(e, str) and EmojiMark.accepts(e)]
        return tuple(dict.fromkeys(valid))[:MAX_RECENT]

    def _write(self) -> None:
        """Store the emojis; a failure is logged, never raised."""
        if self._path is None:
            return
        temp = self._path.with_suffix(".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(self._recent), encoding="utf-8")
            temp.replace(self._path)
        except OSError as err:
            logger.warning("Could not remember emojis in %s: %s", self._path, err)


@cache
def emoji_catalog() -> EmojiCatalog:
    """Return the emojis, read the first time they are asked for."""
    return EmojiCatalog.load(EmojiArt.can_draw)
