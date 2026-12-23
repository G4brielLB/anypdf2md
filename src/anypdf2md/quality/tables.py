"""Validates Markdown and HTML table structural integrity (consistent column counts)."""

from __future__ import annotations

import re
from html.parser import HTMLParser

from anypdf2md.domain.models import Document, IssueSeverity, QualityIssue, Table

_SEPARATOR_CELL_RE = re.compile(r"^:?-{2,}:?$")


class _HtmlTableGridParser(HTMLParser):
    """Computes effective column widths per <tr> accounting for rowspan and colspan."""

    def __init__(self) -> None:
        super().__init__()
        self.row_widths: list[int] = []
        self._active_rowspans: dict[int, int] = {}
        self._new_rowspans: dict[int, int] = {}
        self._in_row = False
        self._col_cursor = 0
        self._current_row_width = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "tr":
            self._in_row = True
            self._new_rowspans = {}
            self._col_cursor = 0
            self._current_row_width = 0
            self._advance_past_rowspans()
        elif t in {"td", "th"} and self._in_row:
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            colspan = self._parse_span(attr_map.get("colspan", "1"))
            rowspan = self._parse_span(attr_map.get("rowspan", "1"))

            self._advance_past_rowspans()
            for offset in range(colspan):
                col = self._col_cursor + offset
                if rowspan > 1:
                    self._new_rowspans[col] = max(
                        self._new_rowspans.get(col, 0),
                        rowspan - 1,
                    )
            self._col_cursor += colspan
            self._current_row_width = max(self._current_row_width, self._col_cursor)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "tr" and self._in_row:
            if self._active_rowspans:
                max_occupied = max(self._active_rowspans.keys()) + 1
                self._current_row_width = max(self._current_row_width, max_occupied)
            self.row_widths.append(self._current_row_width)
            next_spans: dict[int, int] = {}
            for col, remaining in self._active_rowspans.items():
                if remaining > 1:
                    next_spans[col] = remaining - 1
            for col, span in self._new_rowspans.items():
                next_spans[col] = max(next_spans.get(col, 0), span)
            self._active_rowspans = next_spans
            self._new_rowspans = {}
            self._in_row = False

    def _advance_past_rowspans(self) -> None:
        while self._col_cursor in self._active_rowspans:
            self._col_cursor += 1

    @staticmethod
    def _parse_span(raw: str) -> int:
        try:
            return max(1, int(raw.strip()))
        except ValueError:
            return 1


class TableQualityChecker:
    """Checks Markdown and HTML tables for consistent column counts and corrupted cells."""

    @property
    def name(self) -> str:
        return "table-quality"

    def check(self, document: Document) -> list[QualityIssue]:
        issues: list[QualityIssue] = []
        for tbl in document.tables:
            if tbl.html.strip() and (tbl.has_merged_cells or not tbl.markdown.strip()):
                issues.extend(self._check_html_table(tbl))
            elif tbl.markdown.strip():
                issues.extend(self._check_markdown_table(tbl))
        return issues

    def _check_markdown_table(self, tbl: Table) -> list[QualityIssue]:
        issues: list[QualityIssue] = []
        lines = [ln.strip() for ln in tbl.markdown.strip().splitlines() if ln.strip()]
        if len(lines) < 2:
            issues.append(
                QualityIssue(
                    code="TABLE_TOO_SHORT",
                    message=f"{tbl.table_id}: Markdown table has fewer than 2 lines.",
                    severity=IssueSeverity.WARNING,
                    page_number=tbl.page_number,
                    checker=self.name,
                )
            )
            return issues

        col_counts = [self._count_md_cells(ln) for ln in lines]
        expected = col_counts[0]
        if expected < 2 or any(c != expected for c in col_counts):
            issues.append(
                QualityIssue(
                    code="TABLE_COLUMN_MISMATCH",
                    message=(
                        f"{tbl.table_id}: inconsistent Markdown table column counts "
                        f"{sorted(set(col_counts))} (expected {expected} columns)."
                    ),
                    severity=IssueSeverity.ERROR,
                    page_number=tbl.page_number,
                    checker=self.name,
                )
            )

        sep_cells = self._split_md_cells(lines[1])
        if not sep_cells or not all(_SEPARATOR_CELL_RE.match(c) for c in sep_cells):
            issues.append(
                QualityIssue(
                    code="TABLE_MALFORMED_SEPARATOR",
                    message=f"{tbl.table_id}: invalid Markdown header separator row.",
                    severity=IssueSeverity.WARNING,
                    page_number=tbl.page_number,
                    checker=self.name,
                )
            )

        if "\ufffd" in tbl.markdown:
            issues.append(
                QualityIssue(
                    code="TABLE_CORRUPTED_CHAR",
                    message=f"{tbl.table_id}: contains replacement character U+FFFD in cell text.",
                    severity=IssueSeverity.WARNING,
                    page_number=tbl.page_number,
                    checker=self.name,
                )
            )
        return issues

    def _check_html_table(self, tbl: Table) -> list[QualityIssue]:
        issues: list[QualityIssue] = []
        parser = _HtmlTableGridParser()
        parser.feed(tbl.html)
        parser.close()

        non_empty_rows = [w for w in parser.row_widths if w > 0]
        if not non_empty_rows:
            issues.append(
                QualityIssue(
                    code="HTML_TABLE_EMPTY",
                    message=f"{tbl.table_id}: HTML table has no data rows.",
                    severity=IssueSeverity.WARNING,
                    page_number=tbl.page_number,
                    checker=self.name,
                )
            )
            return issues

        unique_widths = sorted(set(non_empty_rows))
        if len(unique_widths) > 1:
            issues.append(
                QualityIssue(
                    code="HTML_TABLE_COLUMN_MISMATCH",
                    message=(
                        f"{tbl.table_id}: HTML table rows have inconsistent effective column "
                        f"widths {unique_widths} after accounting for colspan/rowspan."
                    ),
                    severity=IssueSeverity.WARNING,
                    page_number=tbl.page_number,
                    checker=self.name,
                )
            )

        if "\ufffd" in tbl.html:
            issues.append(
                QualityIssue(
                    code="TABLE_CORRUPTED_CHAR",
                    message=f"{tbl.table_id}: HTML table contains replacement character U+FFFD.",
                    severity=IssueSeverity.WARNING,
                    page_number=tbl.page_number,
                    checker=self.name,
                )
            )
        return issues

    @staticmethod
    def _split_md_cells(line: str) -> list[str]:
        trimmed = line.strip()
        if trimmed.startswith("|"):
            trimmed = trimmed[1:]
        if trimmed.endswith("|"):
            trimmed = trimmed[:-1]
        return [c.strip() for c in trimmed.split("|")]

    @classmethod
    def _count_md_cells(cls, line: str) -> int:
        return len(cls._split_md_cells(line))
