"""Which files are videos."""

from __future__ import annotations

from pathlib import Path
from typing import Final

VIDEO_TYPES: Final = frozenset(
    {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".wmv"}
)
OPEN_FILTER: Final = (
    "Images and videos (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp "
    + " ".join(f"*{suffix}" for suffix in sorted(VIDEO_TYPES))
    + ")"
)


def is_video(path: Path) -> bool:
    """Return whether ``path`` is named like a video."""
    return path.suffix.lower() in VIDEO_TYPES
