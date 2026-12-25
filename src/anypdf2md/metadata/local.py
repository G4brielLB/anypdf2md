"""Local heuristic extractor for title, authors, abstract, keywords, year, and DOI."""

from __future__ import annotations

import re
from pathlib import Path

from anypdf2md.domain.models import Document, Metadata
from anypdf2md.metadata.published_year import find_published_year, read_first_page
from anypdf2md.metadata.title import resolve_title
from anypdf2md.text_patterns import DOI_RE, YEAR_RE

_KEYWORDS_RE = re.compile(
    r"^(?:\*\*|__)?(?:Keywords?|Key\s+words?|Index\s+Terms|Palavras-chave)"
    r"(?:\*\*|__)?\s*[:\u2014\u2013-]\s*(.+)$",
    re.IGNORECASE | re.MULTILINE,
)
_ABSTRACT_SECTION_RE = re.compile(
    r"(?:^|\n)#{1,4}\s*(?:Abstract|Resumo)\s*\n+([\s\S]+?)(?=\n#{1,4}\s+|\Z)",
    re.IGNORECASE,
)
_INLINE_ABSTRACT_RE = re.compile(
    r"(?:^|\n)(?:\*\*|__)?(?:Abstract|Resumo)(?:\*\*|__)?\s*[:\u2014\u2013.-]\s*(.+?)(?=\n\n|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_SUPERSCRIPT_RE = re.compile(r"<sup>.*?</sup>|\$\s*\^.*?\$", re.IGNORECASE)
# Backends write footnotes in <small>, and one can follow the abstract on the same page
_FOOTNOTE_RE = re.compile(r"<small>.*?</small>", re.IGNORECASE | re.DOTALL)
_INLINE_TAG_RE = re.compile(r"</?(?:sup|sub|small|u|b|i|em|strong|span)\b[^<>]*>", re.IGNORECASE)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][^<>]*>")
_EMPHASIS_RE = re.compile(r"\*\*|__|(?<!\w)[*_](?=\w)")
_AUTHOR_MARK_RE = re.compile(r"[\d*†‡§¶‖\u2217\u22c6⋄♠♣✉]+")
# Two to six words, starting and ending capitalized; particles such as "de las" may be lowercase
_PERSON_NAME_RE = re.compile(
    r"[A-ZÀ-ÖØ-ÞĀ-Ž][\w.'\u2019-]*(?:\s+[\w.'\u2019-]+){0,4}\s+[A-ZÀ-ÖØ-ÞĀ-Ž][\w.'\u2019-]*"
)
# "**Ana Lima**<sup>*</sup> Some Lab ana@lab.org": only the bold part is the name
_BOLD_LEAD_RE = re.compile(r"\*\*([^*]+)\*\*")
# IEEE papers print the membership of each author after the name: "Ana Lima, Senior Member, IEEE"
_MEMBERSHIP_RE = re.compile(
    r"(?:(?:graduate|student|senior|life|associate)\s+)*(?:member|fellow)(?:\s+(?:ieee|acm))?"
    r"|ieee|acm",
    re.IGNORECASE,
)
# File names from reference managers: "Lima et al. - 2016 - Title"
_REFERENCE_NAME_RE = re.compile(r"(?:^| - )((?:19|20)\d{2}) - ")
_EMAIL_RE = re.compile(r"\S+@\S+")
_AFFILIATION_HINT_RE = re.compile(
    r"\b(?:university|institute|department|college|school|laboratory|lab|center|centre|"
    r"faculty|hospital|corporation|inc\.|ltd\.|research|china|usa|brazil|germany|uk)\b",
    re.IGNORECASE,
)


class LocalAcademicMetadataExtractor:
    """Extracts bibliographic metadata strictly from local PDF/Markdown content."""

    def extract(self, document: Document) -> Metadata:
        meta = document.metadata
        md = document.markdown

        meta.title = resolve_title(document)

        if not meta.doi:
            doi = self._extract_doi(md)
            if doi:
                meta.doi = doi
                if not meta.url:
                    meta.url = f"https://doi.org/{doi}"

        if not meta.abstract:
            abstract = self._extract_abstract(md)
            if abstract:
                meta.abstract = abstract

        if not meta.keywords:
            meta.keywords = self._extract_keywords(md)

        if not meta.authors:
            meta.authors = self._extract_authors(md)

        if meta.year_is_guess:
            year = self._find_better_year(document.source_pdf)
            if year is not None:
                meta.year, meta.year_is_guess = year, False
        elif meta.year is None:
            meta.year = self._extract_year(md, document.source_pdf.stem)

        return meta

    @staticmethod
    def _extract_doi(markdown: str) -> str:
        # Search front matter first, then tail (some journals put DOI on the last page)
        head = markdown[:6000]
        tail = markdown[-3000:] if len(markdown) > 6000 else ""
        for region in (head, tail):
            match = DOI_RE.search(region)
            if match:
                return match.group(1).rstrip(".,;)]}")
        return ""

    @classmethod
    def _extract_abstract(cls, markdown: str) -> str:
        abstract = _FOOTNOTE_RE.sub("", _COMMENT_RE.sub("", cls._find_abstract(markdown)))
        abstract = _INLINE_TAG_RE.sub("", abstract)
        return re.sub(r"\n{3,}", "\n\n", abstract).strip()[:3000]

    @staticmethod
    def _find_abstract(markdown: str) -> str:
        head = markdown[:12000]
        sec_match = _ABSTRACT_SECTION_RE.search(head)
        if sec_match:
            raw = sec_match.group(1).strip()
            # Drop trailing Keywords line if captured inside abstract block
            raw = _KEYWORDS_RE.sub("", raw).strip()
            return raw

        inline_match = _INLINE_ABSTRACT_RE.search(head)
        if inline_match:
            cleaned = re.sub(r"^(?:\*\*|__)+\s*", "", inline_match.group(1).strip())
            return cleaned
        return ""

    @staticmethod
    def _extract_keywords(markdown: str) -> list[str]:
        head = markdown[:12000]
        match = _KEYWORDS_RE.search(head)
        if not match:
            return []
        raw = match.group(1).strip().rstrip(".")
        parts = re.split(r"[;•·,]", raw)
        cleaned: list[str] = []
        seen: set[str] = set()
        for part in parts:
            kw = re.sub(r"[*_`]+", "", part).strip()
            if kw and len(kw) <= 60 and kw.lower() not in seen:
                seen.add(kw.lower())
                cleaned.append(kw)
        return cleaned

    @classmethod
    def _extract_authors(cls, markdown: str) -> list[str]:
        """Heuristic extraction of the author lines between the paper title and Abstract."""
        lines = [ln.strip() for ln in markdown[:6000].splitlines() if ln.strip()]
        if len(lines) < 2:
            return []

        title_idx = next((i for i, ln in enumerate(lines) if ln.startswith("#")), 0)
        authors: list[str] = []
        for line in lines[title_idx + 1 : title_idx + 30]:
            plain = _EMPHASIS_RE.sub("", line)
            if line.startswith("#") or plain.lower().startswith(("abstract", "resumo", "1.")):
                break
            names = cls._parse_author_line(line)
            if names:
                authors.extend(name for name in names if name not in authors)
            elif authors:
                # Author lines are contiguous: what follows is affiliations or body text
                break
        return authors

    @staticmethod
    def _parse_author_line(line: str) -> list[str]:
        """Return the names in a line, or an empty list when it is not mostly names."""
        if line.startswith(("![", "|", "$", "http")):
            return []
        if _EMAIL_RE.search(line):
            lead = _BOLD_LEAD_RE.match(line)
            if lead is None or _EMAIL_RE.search(lead.group(1)):
                return []
            line = lead.group(1)
        text = _SUPERSCRIPT_RE.sub(" ", line)
        text = _HTML_TAG_RE.sub(" ", text)
        text = _EMPHASIS_RE.sub("", text.replace("\\", ""))
        text = _AUTHOR_MARK_RE.sub(" ", text)
        text = re.sub(r"\s+(?:and|e|&)\s+|;", ",", text)
        if _AFFILIATION_HINT_RE.search(text):
            return []
        candidates = [re.sub(r"\s+", " ", c).strip(" .:") for c in text.split(",")]
        candidates = [c for c in candidates if c and not _MEMBERSHIP_RE.fullmatch(c)]
        names = [c for c in candidates if _PERSON_NAME_RE.fullmatch(c)]
        return names if names and len(names) * 2 > len(candidates) else []

    @staticmethod
    def _find_better_year(pdf_path: Path) -> int | None:
        """Look for a year chosen by a person before trusting the date of the file."""
        reference = _REFERENCE_NAME_RE.search(pdf_path.stem)
        if reference:
            return int(reference.group(1))
        printed = find_published_year(read_first_page(pdf_path))
        in_name = YEAR_RE.search(pdf_path.stem)
        return printed or (int(in_name.group(1)) if in_name else None)

    @staticmethod
    def _extract_year(markdown: str, pdf_stem: str) -> int | None:
        stem_match = YEAR_RE.search(pdf_stem)
        if stem_match:
            return int(stem_match.group(1))
        head_match = YEAR_RE.search(markdown[:3000])
        if head_match:
            year = int(head_match.group(1))
            if 1900 <= year <= 2100:
                return year
        return None
