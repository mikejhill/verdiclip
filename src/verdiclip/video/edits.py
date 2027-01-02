"""Which parts of a video to keep."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Final, Self

SHORTEST: Final = 0.1  # Seconds; less than this can't be selected or left over


@dataclass(frozen=True, slots=True, order=True)
class Span:
    """A stretch of the original video, in seconds."""

    start: float
    end: float

    @property
    def length(self) -> float:
        """Return how long it lasts."""
        return self.end - self.start

    @classmethod
    def between(cls, one: float, other: float) -> Self:
        """Return the span from the earlier to the later moment."""
        return cls(min(one, other), max(one, other))

    def overlap(self, other: Span) -> Span | None:
        """Return what both cover, if anything."""
        start, end = max(self.start, other.start), min(self.end, other.end)
        return Span(start, end) if end > start else None


@dataclass(frozen=True, slots=True)
class Edits:
    """What the user did to a video; the file itself stays as it is."""

    duration: float  # Of the original
    kept: tuple[Span, ...]  # In order, not touching
    muted: bool = False

    @classmethod
    def none(cls, duration: float) -> Self:
        """Return an untouched video."""
        return cls(duration, (Span(0.0, duration),))

    @property
    def length(self) -> float:
        """Return how long the edited video lasts."""
        return sum(span.length for span in self.kept)

    @property
    def removed(self) -> tuple[Span, ...]:
        """Return the parts that are left out."""
        edges = [0.0]
        for span in self.kept:
            edges += [span.start, span.end]
        edges.append(self.duration)
        gaps = zip(edges[::2], edges[1::2], strict=True)
        return tuple(Span(a, b) for a, b in gaps if b > a)

    def keep_only(self, span: Span) -> Self:
        """Leave out everything outside ``span``."""
        return self._with(
            [both for kept in self.kept if (both := kept.overlap(span)) is not None]
        )

    def cut(self, span: Span) -> Self:
        """Leave out ``span``."""
        left: list[Span] = []
        for kept in self.kept:
            left += (
                Span(kept.start, min(kept.end, span.start)),
                Span(max(kept.start, span.end), kept.end),
            )
        return self._with([part for part in left if part.length > 0])

    def put_back(self, span: Span) -> Self:
        """Keep ``span`` again."""
        if span.length <= 0:
            return self
        merged: list[Span] = []
        for part in sorted([*self.kept, span]):
            if merged and part.start <= merged[-1].end:
                merged[-1] = Span(merged[-1].start, max(merged[-1].end, part.end))
            else:
                merged.append(part)
        return self._with(merged)

    def with_sound(self, *, muted: bool) -> Self:
        """Leave the sound out, or keep it."""
        return replace(self, muted=muted)

    def _with(self, kept: list[Span]) -> Self:
        """Return the change, unless it would leave no video."""
        if sum(span.length for span in kept) < min(SHORTEST, self.duration):
            return self
        return replace(self, kept=tuple(kept))

    def kept_from(self, moment: float) -> tuple[Span, ...]:
        """Return what plays from ``moment`` of the original on."""
        return tuple(
            Span(max(span.start, moment), span.end)
            for span in self.kept
            if span.end > moment
        )

    def original_moment(self, seconds: float) -> float:
        """Return which moment of the original plays at ``seconds``."""
        for span in self.kept:
            if seconds < span.length:
                return span.start + seconds
            seconds -= span.length
        return self.kept[-1].end
