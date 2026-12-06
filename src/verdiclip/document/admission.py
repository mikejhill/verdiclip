"""Small metadata for an ordinary screenshot admitted to an editor tab."""

from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from verdiclip.capture.models import Capture


@dataclass(frozen=True, slots=True)
class CaptureProvenance:
    """Identify a completed screenshot without retaining another pixel payload."""

    capture_id: str
    title: str
    created_at: datetime
    # Display scaling of the captured monitor (1.0 at 100%); None if unknown
    scale: float | None = None
    # The window an area capture lay inside, when ``title`` is generic
    window_title: str = ""

    @classmethod
    def from_capture(
        cls, capture: Capture, scale: float | None = None
    ) -> "CaptureProvenance":
        """Assign tab identity after the original capture lifecycle has completed."""
        return cls.create(capture.title, capture.taken_at, scale, capture.window_title)

    @classmethod
    def create(
        cls,
        title: str,
        created_at: datetime,
        scale: float | None = None,
        window_title: str = "",
    ) -> "CaptureProvenance":
        """Assign completed-image identity without inventing a screen rectangle."""
        return cls(uuid4().hex, title, created_at, scale, window_title)
