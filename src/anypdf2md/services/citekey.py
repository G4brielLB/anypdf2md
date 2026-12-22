"""Better BibTeX compatible citation key generator."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from anypdf2md.config.settings import CitekeyConfig
from anypdf2md.domain.models import Metadata

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "by",
        "for",
        "from",
        "in",
        "into",
        "of",
        "on",
        "or",
        "the",
        "to",
        "towards",
        "using",
        "via",
        "with",
        "da",
        "das",
        "de",
        "do",
        "dos",
        "e",
        "em",
        "na",
        "no",
        "o",
        "os",
        "para",
        "por",
        "um",
        "uma",
    }
)

_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9]+")


class BetterBibTexCitekeyGenerator:
    """Generates citekeys like `[auth][year][shorttitle]` (e.g., `smith2024transformers`)."""

    def __init__(self, config: CitekeyConfig | None = None) -> None:
        self._config = config or CitekeyConfig()

    def generate(self, metadata: Metadata, source_pdf: Path) -> str:
        author_token = self._extract_author_token(metadata, source_pdf)
        year_token = self._extract_year_token(metadata, source_pdf)
        title_token = self._extract_shorttitle_token(metadata, source_pdf)

        key = self._config.pattern
        key = key.replace("[auth]", author_token)
        key = key.replace("[year]", year_token)
        key = key.replace("[shorttitle]", title_token)

        key = self._sanitize(key)
        if not key:
            key = self._sanitize(source_pdf.stem) or "untitled"
        return key

    def _extract_author_token(self, metadata: Metadata, source_pdf: Path) -> str:
        if metadata.authors:
            first_author = metadata.authors[0].strip()
            if "," in first_author:
                surname = first_author.split(",", maxsplit=1)[0].strip()
            else:
                parts = first_author.split()
                surname = parts[-1] if parts else ""
            cleaned = self._sanitize(surname)
            if cleaned:
                return cleaned

        stem = source_pdf.stem.replace("_", " ")
        # Detect Zotero-like filename "Author et al. - 2024 - Title"
        if " - " in stem:
            lead = stem.split(" - ", maxsplit=1)[0].strip()
            lead = re.sub(r"\bet\s+al\.?", "", lead, flags=re.IGNORECASE).strip()
            lead = lead.split(",")[0].strip()
            parts = _WORD_RE.findall(lead)
            if parts and not _YEAR_RE.fullmatch(parts[0]):
                return self._sanitize(parts[-1])
        return "unknown"

    def _extract_year_token(self, metadata: Metadata, source_pdf: Path) -> str:
        if metadata.year is not None:
            return str(metadata.year)
        match = _YEAR_RE.search(source_pdf.stem)
        return match.group(1) if match else ""

    def _extract_shorttitle_token(self, metadata: Metadata, source_pdf: Path) -> str:
        raw_title = metadata.title.strip()
        if not raw_title:
            stem = source_pdf.stem.replace("_", " ")
            raw_title = stem.split(" - ")[-1] if " - " in stem else stem

        words = _WORD_RE.findall(raw_title)
        for word in words:
            normalized = self._sanitize(word)
            if normalized and normalized.lower() not in _STOPWORDS and len(normalized) > 1:
                return normalized
        return self._sanitize(words[0]) if words else "paper"

    def _sanitize(self, value: str) -> str:
        if self._config.ascii_only:
            value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
        value = re.sub(r"[^A-Za-z0-9_-]+", "", value)
        if self._config.lowercase:
            value = value.lower()
        return value
