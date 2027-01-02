"""Which texts are one emoji, by the catalog the picker offers too."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from typing import Final, NamedTuple

CATALOG: Final = Path(__file__).parents[1] / "assets" / "emoji" / "emoji.tsv"
MAX_LENGTH: Final = 32  # Joined emojis, such as families, take several characters
_IN_COLOR: Final = "\ufe0f"  # Says to show a symbol in color; often left out
# The people and hands that take a skin tone: Unicode's Emoji_Modifier_Base
_TAKES_TONE: Final = (
    "\u261d\u26f9\u270a-\u270d\U0001f385\U0001f3c2-\U0001f3c4\U0001f3c7"
    "\U0001f3ca-\U0001f3cc\U0001f442\U0001f443\U0001f446-\U0001f450"
    "\U0001f466-\U0001f469\U0001f46b-\U0001f478\U0001f47c"
    "\U0001f481-\U0001f483\U0001f485-\U0001f487\U0001f48f\U0001f491"
    "\U0001f4aa\U0001f574\U0001f575\U0001f57a\U0001f590\U0001f595\U0001f596"
    "\U0001f645-\U0001f647\U0001f64b-\U0001f64f\U0001f6a3"
    "\U0001f6b4-\U0001f6b6\U0001f6c0\U0001f6cc\U0001f90c\U0001f90f"
    "\U0001f918-\U0001f91f\U0001f926\U0001f930-\U0001f939"
    "\U0001f93c-\U0001f93e\U0001f977\U0001f9b5\U0001f9b6"
    "\U0001f9b8\U0001f9b9\U0001f9bb\U0001f9cd-\U0001f9cf"
    "\U0001f9d1-\U0001f9dd\U0001fac3-\U0001fac5\U0001faf0-\U0001fafa"
)
_SKIN_TONE: Final = re.compile(f"(?<=[{_TAKES_TONE}])[\U0001f3fb-\U0001f3ff]")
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
    plain = {e.text.replace(_IN_COLOR, "") for e in catalog_entries()}
    # A handshake in two skin tones joins a right and a left hand
    return frozenset(plain | {"\U0001faf1\u200d\U0001faf2"})


def is_emoji(text: str) -> bool:
    """Return True if ``text`` is one known emoji, in any skin tone, or a flag."""
    if len(text) > MAX_LENGTH:
        return False
    plain = _SKIN_TONE.sub("", text)
    return plain.replace(_IN_COLOR, "") in _known() or _FLAG.fullmatch(text) is not None
