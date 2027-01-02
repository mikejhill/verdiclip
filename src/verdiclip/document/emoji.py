"""Which texts are one emoji, by the catalog the picker offers too."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from typing import Final, NamedTuple

CATALOG: Final = Path(__file__).parents[1] / "assets" / "emoji" / "emoji.tsv"
MAX_LENGTH: Final = 32  # Joined emojis, such as families, take several characters
_IN_COLOR: Final = "\ufe0f"  # Says to show a symbol in color; often left out
_SKIN_TONE: Final = re.compile("(?<![\U0001f3fb-\U0001f3ff])[\U0001f3fb-\U0001f3ff]")
# The picker offers none of these, since Windows may draw them as letters
_FLAG: Final = re.compile(
    "[\U0001f1e6-\U0001f1ff]{2}|\U0001f3f4[\U000e0020-\U000e007e]+\U000e007f"
)


class CatalogEntry(NamedTuple):
    """One line of the catalog."""

    group: int
    text: str
    name: str
    keywords: str


@cache
def catalog_entries() -> tuple[CatalogEntry, ...]:
    """Return the bundled catalog, read the first time it is asked for."""
    lines = CATALOG.read_text(encoding="utf-8").splitlines()
    fields = (line.split("\t") for line in lines)
    return tuple(
        CatalogEntry(int(group), text, name, keywords)
        for group, text, name, keywords in fields
    )


@cache
def _known() -> frozenset[str]:
    return frozenset(e.text.replace(_IN_COLOR, "") for e in catalog_entries())


def is_emoji(text: str) -> bool:
    """Return True if ``text`` is one known emoji, in any skin tone, or a flag."""
    if len(text) > MAX_LENGTH:
        return False
    plain = _SKIN_TONE.sub("", text)
    return plain.replace(_IN_COLOR, "") in _known() or _FLAG.fullmatch(text) is not None
