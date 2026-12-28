"""Parts of a document are only joined when every page has a known place."""

from __future__ import annotations

import pytest

from anypdf2md.backends.page_parts import (
    PagePart,
    format_pages,
    in_page_order,
    only_pages,
    separable_pages,
)


def _never(_page: int) -> bool:
    return False


def _marked(*pages: int) -> str:
    return "\n\n".join(f"<!-- page: {page} -->\n\nText {page}" for page in pages)


@pytest.mark.parametrize(
    ("pages", "expected"), [([1, 2, 3, 7], "1-3,7"), ([5], "5"), ([4, 2, 1], "1-2,4")]
)
def test_pages_are_written_as_ranges(pages: list[int], expected: str) -> None:
    assert format_pages(pages) == expected


def test_pages_of_all_parts_are_put_in_order() -> None:
    parts = [PagePart([1, 2, 4], _marked(1, 2, 4)), PagePart([3], _marked(3))]
    assert in_page_order(parts, 4, _never) == [_marked(1, 2), _marked(3), _marked(4)]


@pytest.mark.parametrize(
    "parts",
    [
        [PagePart([1, 2], _marked(1, 2))],  # Page 3 was never read
        [PagePart([1, 2], _marked(1, 2)), PagePart([2, 3], _marked(2, 3))],  # Page 2 twice
        [PagePart([1, 2], _marked(1, 2)), PagePart([3], "Text 3")],
        [PagePart([1, 3], _marked(1)), PagePart([2], _marked(2))],  # Page 3 is with page 1
        [PagePart([1, 2], _marked(1, 3)), PagePart([3], _marked(3))],
    ],
)
def test_page_without_a_known_place_refuses_the_result(parts: list[PagePart]) -> None:
    assert in_page_order(parts, 3, _never) is None


def test_page_without_marker_is_accepted_when_blank_or_after_its_neighbor() -> None:
    joined = [PagePart([1, 2], _marked(1)), PagePart([3], _marked(3))]
    assert in_page_order(joined, 3, _never) == [_marked(1), _marked(3)]
    blank = [PagePart([1, 3], _marked(1)), PagePart([2], _marked(2))]
    assert in_page_order(blank, 3, lambda page: page == 3) == [_marked(1), _marked(2)]


@pytest.mark.parametrize(
    ("kept", "shared", "expected"),
    [
        ([1, 2, 4], {}, [1, 2, 4]),
        ([1, 2, 4], {2: 1}, [1, 2, 4]),  # Both stay
        ([1, 2, 4], {4: 3}, [1, 2]),  # Page 4 starts inside a paragraph of page 3
        ([1, 2, 4], {3: 2, 2: 1}, [4]),  # And so does page 3, up to page 1
        ([1, 2, 4], {4: 2}, [1]),  # The paragraph jumps over page 3
    ],
)
def test_page_that_shares_a_paragraph_stays_with_it(
    kept: list[int], shared: dict[int, int], expected: list[int]
) -> None:
    assert separable_pages(kept, shared) == expected


def test_pages_are_cut_by_their_markers() -> None:
    assert only_pages(_marked(1, 2, 3), [1, 3]) == _marked(1, 3)
    assert only_pages(f"Lost\n\n{_marked(1, 2)}", [2]) == f"Lost\n\n{_marked(2)}"


def test_paragraph_that_jumps_over_another_part_refuses_the_result() -> None:
    parts = [PagePart([1, 3], _marked(1, 3), {3: 1}), PagePart([2], _marked(2))]
    assert in_page_order(parts, 3, _never) is None
    whole = [PagePart([1, 2, 3], _marked(1, 2, 3), {3: 1})]
    assert in_page_order(whole, 3, _never) == [_marked(1, 2, 3)]
