"""Keeping, cutting, and putting back parts of a video."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from hypothesis import given
from hypothesis import strategies as st

from verdiclip.video.edits import Edits, Span


def test_an_untouched_video_is_kept_whole() -> None:
    """Nothing is removed at first."""
    edits = Edits.none(10)
    assert edits.kept == (Span(0, 10),)
    assert edits.removed == ()
    assert edits.length == 10


def test_trim_then_cut_then_put_back() -> None:
    """Each step builds on the last."""
    trimmed = Edits.none(10).keep_only(Span(2, 8))
    assert trimmed.removed == (Span(0, 2), Span(8, 10))

    cut = trimmed.cut(Span(4, 5))
    assert cut.kept == (Span(2, 4), Span(5, 8))
    assert cut.length == 5

    assert cut.put_back(Span(1, 4.5)).kept == (Span(1, 4.5), Span(5, 8))
    assert cut.put_back(Span(4, 5)).kept == (Span(2, 8),)


@pytest.mark.parametrize(
    "change",
    [
        lambda e: e.cut(Span(0, 10)),
        lambda e: e.cut(Span(0, 9.95)),
        lambda e: e.cut(Span(3, 4)).keep_only(Span(3, 4)),
    ],
    ids=["all", "nearly-all", "only-a-cut-part"],
)
def test_something_is_always_left(change: Callable[[Edits], Edits]) -> None:
    """An edit that would leave no video changes nothing."""
    assert change(Edits.none(10)).length >= 9


@pytest.mark.parametrize(
    ("moment", "first"), [(0, Span(2, 4)), (3, Span(3, 4)), (4.5, Span(5, 8))]
)
def test_playing_starts_at_the_next_kept_moment(moment: float, first: Span) -> None:
    """Cut parts are skipped."""
    edits = Edits.none(10).keep_only(Span(2, 8)).cut(Span(4, 5))
    assert edits.kept_from(moment)[0] == first
    assert edits.kept_from(9) == ()


def test_edited_time_maps_to_the_original() -> None:
    """Time in the saved video runs over the kept parts."""
    edits = Edits.none(10).cut(Span(2, 5))
    assert edits.original_moment(1) == 1
    assert edits.original_moment(2) == 5
    assert edits.original_moment(99) == 10


def test_overlap_and_order() -> None:
    """Spans that only touch share nothing."""
    assert Span.between(5, 2) == Span(2, 5)
    assert Span(0, 2).overlap(Span(2, 3)) is None
    assert Span(0, 2).overlap(Span(1, 3)) == Span(1, 2)


_spans = st.tuples(st.integers(0, 100), st.integers(0, 100)).map(
    lambda ends: Span.between(*ends)
)


@given(st.lists(st.tuples(st.sampled_from(["cut", "keep_only", "put_back"]), _spans)))
def test_any_edits_leave_ordered_parts(steps: list[tuple[str, Span]]) -> None:
    """Kept and removed parts always tile the video."""
    edits = Edits.none(100)
    for name, span in steps:
        edits = getattr(edits, name)(span)
        parts = sorted([*edits.kept, *edits.removed])
        assert all(part.length > 0 for part in edits.kept)
        assert [p.start for p in parts[1:]] == [p.end for p in parts[:-1]]
        assert (parts[0].start, parts[-1].end) == (0, 100)
