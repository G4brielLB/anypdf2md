"""Local heuristic extractor for title, authors, abstract, keywords, year, and DOI."""

from __future__ import annotations

import re

from anypdf2md.domain.models import Document, Metadata

_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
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
_GENERIC_TITLE_RE = re.compile(
    r"^(?:microsoft\s+word|untitled|document|paper|article|slide|powerpoint|tex\s+output|"
    r"[a-z]+-\d+-\d+)",
    re.IGNORECASE,
)
_SUPERSCRIPT_RE = re.compile(r"<sup>.*?</sup>|\$\s*\^.*?\$", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][^<>]*>")
_EMPHASIS_RE = re.compile(r"\*\*|__|(?<!\w)[*_](?=\w)")
_AUTHOR_MARK_RE = re.compile(r"[\d*†‡§¶‖\u2217\u22c6⋄♠♣✉]+")
# Two to six words, starting and ending capitalized; particles such as "de las" may be lowercase
_PERSON_NAME_RE = re.compile(
    r"[A-ZÀ-ÖØ-Þ][\w.'\u2019-]*(?:\s+[\w.'\u2019-]+){0,4}\s+[A-ZÀ-ÖØ-Þ][\w.'\u2019-]*"
)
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

        if self._needs_better_title(meta.title, document.source_pdf.stem):
            inferred_title = self._extract_title(document)
            if inferred_title:
                meta.title = inferred_title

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

        if meta.year is None:
            meta.year = self._extract_year(md, document.source_pdf.stem)

        return meta

    @staticmethod
    def _needs_better_title(current_title: str, pdf_stem: str) -> bool:
        cleaned = current_title.strip()
        if not cleaned or cleaned == pdf_stem:
            return True
        if _GENERIC_TITLE_RE.match(cleaned):
            return True
        return cleaned.lower().endswith((".pdf", ".doc", ".docx", ".tex"))

    @staticmethod
    def _extract_title(document: Document) -> str:
        skip_titles = {"abstract", "introduction", "resumo", "contents", "table of contents"}
        for sec in document.sections[:5]:
            candidate = sec.title.strip()
            if (
                len(candidate) >= 10
                and candidate.lower().rstrip(".:") not in skip_titles
                and not re.match(r"^\d+\.?\s+", candidate)
            ):
                return candidate
        return document.metadata.title or document.source_pdf.stem

    @staticmethod
    def _extract_doi(markdown: str) -> str:
        # Search front matter first, then tail (some journals put DOI on the last page)
        head = markdown[:6000]
        tail = markdown[-3000:] if len(markdown) > 6000 else ""
        for region in (head, tail):
            match = _DOI_RE.search(region)
            if match:
                return match.group(1).rstrip(".,;)]}")
        return ""

    @staticmethod
    def _extract_abstract(markdown: str) -> str:
        head = markdown[:12000]
        sec_match = _ABSTRACT_SECTION_RE.search(head)
        if sec_match:
            raw = sec_match.group(1).strip()
            # Drop trailing Keywords line if captured inside abstract block
            raw = _KEYWORDS_RE.sub("", raw).strip()
            return raw[:3000]

        inline_match = _INLINE_ABSTRACT_RE.search(head)
        if inline_match:
            cleaned = re.sub(r"^(?:\*\*|__)+\s*", "", inline_match.group(1).strip())
            return cleaned[:3000]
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
        if line.startswith(("![", "|", "$", "http")) or _EMAIL_RE.search(line):
            return []
        text = _SUPERSCRIPT_RE.sub(" ", line)
        text = _HTML_TAG_RE.sub(" ", text)
        text = _EMPHASIS_RE.sub("", text.replace("\\", ""))
        text = _AUTHOR_MARK_RE.sub(" ", text)
        text = re.sub(r"\s+(?:and|e|&)\s+|;", ",", text)
        if _AFFILIATION_HINT_RE.search(text):
            return []
        candidates = [re.sub(r"\s+", " ", c).strip(" .:") for c in text.split(",")]
        candidates = [c for c in candidates if c]
        names = [c for c in candidates if _PERSON_NAME_RE.fullmatch(c)]
        return names if names and len(names) * 2 > len(candidates) else []

    @staticmethod
    def _extract_year(markdown: str, pdf_stem: str) -> int | None:
        stem_match = _YEAR_RE.search(pdf_stem)
        if stem_match:
            return int(stem_match.group(1))
        head_match = _YEAR_RE.search(markdown[:3000])
        if head_match:
            year = int(head_match.group(1))
            if 1900 <= year <= 2100:
                return year
        return None
