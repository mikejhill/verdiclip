"""Write the emoji picker's catalog from an unpacked emojibase-data package.

Run ``npm pack emojibase-data``, unpack it, and pass its ``package`` folder:
``uv run python scripts/emoji_catalog.py path/to/package``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Final

TARGET: Final = (
    Path(__file__).parents[1] / "src" / "verdiclip" / "assets" / "emoji" / "emoji.tsv"
)
# Newer emojis are missing from the emoji font of most Windows 11 installs
NEWEST: Final = 15
SKIN_TONES_GROUP: Final = 2
COUNTRY_FLAG_FIRST: Final = 0x1F1E6  # Windows draws country flags as letters
COUNTRY_FLAG_LAST: Final = 0x1F1FF


def catalog(package: Path) -> str:
    """Return one ``group, emoji, name, keywords`` line per emoji, in order."""
    data = json.loads((package / "en" / "data.json").read_text(encoding="utf-8"))
    lines: list[str] = []
    for item in sorted(data, key=lambda entry: entry.get("order", 0)):
        emoji, group = item["emoji"], item.get("group")
        if group is None or group == SKIN_TONES_GROUP or item["version"] > NEWEST:
            continue
        if COUNTRY_FLAG_FIRST <= ord(emoji[0]) <= COUNTRY_FLAG_LAST:
            continue
        if "\U000e007f" in emoji:  # Regional flags, such as Scotland's
            continue
        keywords = " ".join(item.get("tags", []))
        lines.append(f"{group}\t{emoji}\t{item['label']}\t{keywords}")
    return "\n".join(lines) + "\n"


def main() -> None:
    """Write the catalog."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    text = catalog(parser.parse_args().package)
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {len(text.splitlines())} emojis to {TARGET}")  # noqa: T201


if __name__ == "__main__":
    main()
