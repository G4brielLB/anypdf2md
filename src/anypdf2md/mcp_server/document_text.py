"""The text of a converted document, addressed by page and by section."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from anypdf2md.page_markers import PageText, page_marker, read_marked_pages
from anypdf2md.text_patterns import HEADING_RE

_FRONTMATTER_RE = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)
_OWN_MARKER_RE = re.compile(r"^<!-- anypdf2md:[\w:-]+ -->\n?", re.MULTILINE)
_FIGURE_RE = re.compile(r"\]\(figures/([^()\s]+)\)")
_BLOCK_SEPARATOR = "\n\n"


@dataclass(frozen=True, slots=True)
class Section:
    """`number` identifies it, since titles such as "Decision" repeat in the same document."""

    number: int
    title: str
    level: int
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class FigureLink:
    name: str
    page: int | None


class DocumentText:
    """Offsets refer to `text`, which has no page markers."""

    def __init__(self, note: str, page_count: int) -> None:
        body = _OWN_MARKER_RE.sub("", _FRONTMATTER_RE.sub("", note, count=1))
        pages = read_marked_pages(body, page_count)
        self.has_page_numbers = bool(pages)
        self.page_count = page_count
        self.pages = pages or [PageText(0, body.strip())]
        self.text = _BLOCK_SEPARATOR.join(page.text for page in self.pages)
        self._starts: list[int] = []
        offset = 0
        for page in self.pages:
            self._starts.append(offset)
            offset += len(page.text) + len(_BLOCK_SEPARATOR)
        self.sections = self._find_sections()

    def page_at(self, offset: int) -> int | None:
        number = self.pages[max(bisect_right(self._starts, offset) - 1, 0)].number
        return number or None

    def pages_between(self, start: int, end: int) -> tuple[int, int] | None:
        """Return the pages of a range. Pages without text belong to the text before them."""
        if not self.has_page_numbers:
            return None
        first = self.page_at(start) if start > 0 else 1
        following = bisect_left(self._starts, end)
        if end >= len(self.text):
            last: int | None = self.page_count
        elif self._starts[following : following + 1] == [end]:
            last = self.pages[following].number - 1
        else:
            last = self.page_at(max(end - 1, start))
        assert first is not None and last is not None
        return first, max(first, last)

    def range_of_pages(self, first: int, last: int) -> tuple[int, int] | None:
        """Return where these pages are, or nothing when none of them has text."""
        inside = [i for i, page in enumerate(self.pages) if first <= page.number <= last]
        if not inside:
            return None
        end = self._starts[inside[-1]] + len(self.pages[inside[-1]].text)
        return self._starts[inside[0]], end

    def pages_without_text(self, first: int = 1, last: int | None = None) -> list[int]:
        if not self.has_page_numbers:
            return []
        with_text = {page.number for page in self.pages}
        last = self.page_count if last is None else last
        return [number for number in range(first, last + 1) if number not in with_text]

    def figures(self) -> list[FigureLink]:
        return [
            FigureLink(match[1], page.number or None)
            for page in self.pages
            for match in _FIGURE_RE.finditer(page.text)
        ]

    def cut(self, start: int, end: int, limit: int) -> int:
        """Return where to stop so the part fits: at a page if possible, else at a paragraph."""
        if end - start <= limit:
            return end
        latest = start + limit
        page_start = self._starts[bisect_right(self._starts, latest) - 1]
        if page_start > start:
            return page_start
        for separator in (_BLOCK_SEPARATOR, "\n", " "):
            position = self.text.rfind(separator, start + 1, latest)
            if position > start + limit // 2:
                return position + len(separator)
        return latest

    def render(self, start: int, end: int) -> str:
        """Return the text of a range, with a marker where each page starts."""
        parts: list[str] = []
        for page, page_start in zip(self.pages, self._starts, strict=True):
            piece = page.text[max(start - page_start, 0) : max(end - page_start, 0)]
            if piece.strip():
                parts += [page_marker(page.number)] if page.number else []
                parts.append(piece.strip("\n"))
        return _BLOCK_SEPARATOR.join(parts)

    def _find_sections(self) -> list[Section]:
        headings = [match for match in HEADING_RE.finditer(self.text) if match[2].strip()]
        sections: list[Section] = []
        for index, match in enumerate(headings):
            level = len(match[1])
            # Subsections are part of the section
            following = (h.start() for h in headings[index + 1 :] if len(h[1]) <= level)
            end = next(following, len(self.text))
            sections.append(Section(index + 1, match[2].strip(), level, match.start(), end))
        return sections
