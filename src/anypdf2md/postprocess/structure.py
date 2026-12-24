"""Normalizes academic heading hierarchy and LaTeX math delimiters."""

from __future__ import annotations

import re

from anypdf2md.domain.models import Document, Section

_HEADING_LINE_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_NUMBERED_SECTION_RE = re.compile(r"^(\d+(?:\.\d+)*)(?:\.?)\s+\S")
_CANONICAL_SECTIONS: frozenset[str] = frozenset(
    {
        "abstract",
        "introduction",
        "background",
        "related work",
        "related works",
        "literature review",
        "materials and methods",
        "methods",
        "methodology",
        "method",
        "proposed method",
        "proposed approach",
        "experiments",
        "experimental setup",
        "experimental results",
        "results",
        "results and discussion",
        "discussion",
        "limitations",
        "conclusion",
        "conclusions",
        "conclusions and future work",
        "acknowledgments",
        "acknowledgements",
        "references",
        "bibliography",
        "appendix",
        "supplementary material",
        "resumo",
        "introdução",
        "metodologia",
        "métodos",
        "resultados",
        "discussão",
        "conclusão",
        "conclusões",
        "referências",
    }
)
_STANDALONE_CANONICAL_RE = re.compile(
    r"^(?:\*\*|__)?([A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ\s&-]{2,40})(?:\*\*|__)?\.?$"
)
_BRACKET_DISPLAY_MATH_RE = re.compile(r"\\\[([\s\S]+?)\\\]")
_PAREN_INLINE_MATH_RE = re.compile(r"\\\((.+?)\\\)")

# "§ 2º O" read as a formula: § $2^{\\circ}O$
_LEGAL_ORDINAL_RE = re.compile(
    r"((?:§|\bart\.?)\s*)\$\s*(\d+)\s*\^\s*\{?\\circ\}?\s*(\w?)\s*\$\s*", re.IGNORECASE
)


def _format_ordinal(match: re.Match[str]) -> str:
    prefix, number, article = match.groups()
    return f"{prefix}{number}º {article + ' ' if article else ''}"


_ORDERED_ITEM_RE = re.compile(r"(\d{1,9})\. (?=\S)")


def _keep_item_numbers(markdown: str) -> str:
    """Escape list numbers that follow a gap, because Markdown viewers would renumber them."""
    result: list[str] = []
    expected: int | None = None
    for line in markdown.split("\n"):
        match = _ORDERED_ITEM_RE.match(line)
        if match is None:
            result.append(line)
            if line.strip() and not line.startswith(" "):
                expected = None
            continue
        number = int(match.group(1))
        if expected is None or number == expected:
            result.append(line)
            expected = number + 1
        else:
            result += ["", f"{number}\\. {line[match.end() :]}", ""]
            expected = None
    return "\n".join(result)


class AcademicStructurePostProcessor:
    """Normalizes section heading levels (##, ###, ####) and LaTeX delimiters."""

    @property
    def name(self) -> str:
        return "academic-structure"

    def process(self, document: Document) -> Document:
        text = self._normalize_math_delimiters(document.markdown)
        text = _LEGAL_ORDINAL_RE.sub(_format_ordinal, text)
        text = _keep_item_numbers(text)
        text, sections = self._normalize_headings(text)
        document.markdown = text
        document.sections = sections
        return document

    @staticmethod
    def _normalize_math_delimiters(markdown: str) -> str:
        text = _BRACKET_DISPLAY_MATH_RE.sub(
            lambda m: f"\n\n$$\n{m.group(1).strip()}\n$$\n\n",
            markdown,
        )
        text = _PAREN_INLINE_MATH_RE.sub(
            lambda m: f"${m.group(1).strip()}$",
            text,
        )
        # Normalize display math blocks with clean blank lines around them (not inside)
        text = re.sub(
            r"\$\$\s*([\s\S]+?)\s*\$\$",
            lambda m: f"\n\n$$\n{m.group(1).strip()}\n$$\n\n",
            text,
        )
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    @classmethod
    def _normalize_headings(cls, markdown: str) -> tuple[str, list[Section]]:
        lines = markdown.splitlines()
        out_lines: list[str] = []
        sections: list[Section] = []
        seen_first_heading = False
        in_math_block = False

        for idx, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("$$"):
                in_math_block = not in_math_block
                out_lines.append(line)
                continue
            if in_math_block:
                out_lines.append(line)
                continue

            heading_match = _HEADING_LINE_RE.match(stripped)
            if heading_match:
                raw_hashes, title = heading_match.group(1), heading_match.group(2).strip()
                level = cls._infer_heading_level(
                    title=title,
                    raw_level=len(raw_hashes),
                    is_first_heading=not seen_first_heading,
                )
                seen_first_heading = True
                out_lines.append(f"{'#' * level} {title}")
                sections.append(Section(title=title, level=level, page_number=1))
                continue

            # Promote standalone canonical section headers (e.g., "**Abstract**" or "References")
            prev_blank = idx == 0 or not lines[idx - 1].strip()
            next_blank = idx + 1 == len(lines) or not lines[idx + 1].strip()
            if prev_blank and next_blank:
                canon_match = _STANDALONE_CANONICAL_RE.match(stripped)
                if canon_match:
                    candidate = canon_match.group(1).strip()
                    if candidate.lower() in _CANONICAL_SECTIONS:
                        seen_first_heading = True
                        out_lines.append(f"## {candidate}")
                        sections.append(Section(title=candidate, level=2, page_number=1))
                        continue

            out_lines.append(line)

        normalized = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()
        return normalized, sections

    @staticmethod
    def _infer_heading_level(*, title: str, raw_level: int, is_first_heading: bool) -> int:
        lower = title.lower().rstrip(".: ")
        if lower in _CANONICAL_SECTIONS:
            return 2

        num_match = _NUMBERED_SECTION_RE.match(title)
        if num_match:
            depth = len(num_match.group(1).split("."))
            # Level 1 ("1. Intro") -> ##, Level 2 ("1.1. Sub") -> ###, Level 3 -> ####
            return min(depth + 1, 5)

        if is_first_heading and raw_level == 1:
            return 1

        return max(2, min(raw_level, 5))
