"""Optional, fail-safe DOI bibliographic lookup via CrossRef API (sends ONLY the DOI)."""

from __future__ import annotations

import json
import re
import unicodedata
from difflib import SequenceMatcher
from html import unescape
from typing import Any
from urllib.parse import quote
from urllib.request import Request, urlopen

from anypdf2md import __version__
from anypdf2md.config.settings import MetadataConfig
from anypdf2md.domain.models import Document, Metadata
from anypdf2md.text_patterns import front_matter

_JATS_TAG_RE = re.compile(r"<[^>]+>")
# A shorter title, such as "Editorial", can be on the first page of any paper
_MIN_TITLE_LETTERS = 15
_SAME_TITLE_RATIO = 0.85


class CrossRefDoiMetadataExtractor:
    """Enriches Metadata using CrossRef when a DOI is present.

    Privacy guarantee: ONLY the DOI string is sent in the request URL; never any PDF content.
    Fail-safe guarantee: network errors, offline environments, or timeouts never fail conversion.
    """

    def __init__(self, config: MetadataConfig | None = None) -> None:
        self._config = config or MetadataConfig()

    def extract(self, document: Document) -> Metadata:
        meta = document.metadata
        if not self._config.fetch_doi or not meta.doi.strip():
            return meta

        payload = self._fetch_crossref(meta.doi.strip())
        if not payload:
            document.warnings.append(
                f"DOI lookup skipped or unavailable for '{meta.doi.strip()}' "
                "(continuing with local metadata)."
            )
            return meta

        message = payload.get("message")
        if not isinstance(message, dict):
            return meta

        if not self._is_same_work(document, message):
            self._reject_doi(document, message)
            return meta

        self._merge_crossref_fields(meta, message)
        return meta

    @classmethod
    def _is_same_work(cls, document: Document, message: dict[str, Any]) -> bool:
        """Whether a title registered for the DOI is the title of this document.

        The first DOI in a paper may be of a work it cites. A citation also prints the title, but
        after the authors, so the title only counts at the start of a line.
        """
        local_title = _letters(document.metadata.title)
        lines = front_matter(document.markdown).splitlines()
        openings = [_letters(" ".join(lines[start:])) for start in range(len(lines))]
        for title in cls._registered_titles(message):
            registered = _letters(title)
            if not registered:
                continue
            is_long = len(registered) >= _MIN_TITLE_LETTERS
            if is_long and any(opening.startswith(registered) for opening in openings):
                return True
            if SequenceMatcher(None, registered, local_title).ratio() >= _SAME_TITLE_RATIO:
                return True
        return False

    @staticmethod
    def _registered_titles(message: dict[str, Any]) -> list[str]:
        titles: list[str] = []
        for key in ("title", "original-title"):
            values = message.get(key)
            if isinstance(values, list):
                titles.extend(value for value in values if isinstance(value, str))
        return titles

    @classmethod
    def _reject_doi(cls, document: Document, message: dict[str, Any]) -> None:
        meta = document.metadata
        doi = meta.doi.strip()
        registered = next(iter(cls._registered_titles(message)), "")
        title = re.sub(r"\s+", " ", registered).strip() or "a work without a title"
        document.warnings.append(
            f"The DOI '{doi}' was not used: CrossRef has it as '{title}', which does not match "
            "this document. Check the title, authors, and year."
        )
        meta.doi = ""
        if meta.url == f"https://doi.org/{doi}":
            meta.url = ""

    def _fetch_crossref(self, doi: str) -> dict[str, Any] | None:
        encoded_doi = quote(doi, safe="")
        url = f"https://api.crossref.org/works/{encoded_doi}"
        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": f"anypdf2md/{__version__}",
            },
        )
        try:
            with urlopen(request, timeout=self._config.doi_timeout_seconds) as resp:
                if getattr(resp, "status", 200) != 200:
                    return None
                data: Any = json.loads(resp.read().decode("utf-8"))
                return data if isinstance(data, dict) else None
        except Exception:
            return None

    @staticmethod
    def _merge_crossref_fields(meta: Metadata, message: dict[str, Any]) -> None:
        titles = message.get("title")
        if isinstance(titles, list) and titles and isinstance(titles[0], str):
            clean_title = re.sub(r"\s+", " ", titles[0]).strip()
            if clean_title:
                meta.title = clean_title

        raw_authors = message.get("author")
        if isinstance(raw_authors, list):
            formatted_authors: list[str] = []
            for entry in raw_authors:
                if not isinstance(entry, dict):
                    continue
                family = str(entry.get("family") or "").strip()
                given = str(entry.get("given") or "").strip()
                if family and given:
                    formatted_authors.append(f"{family}, {given}")
                elif family:
                    formatted_authors.append(family)
                elif given:
                    formatted_authors.append(given)
            if formatted_authors:
                meta.authors = formatted_authors

        containers = message.get("container-title")
        if isinstance(containers, list) and containers and isinstance(containers[0], str):
            journal = re.sub(r"\s+", " ", containers[0]).strip()
            if journal:
                meta.journal = journal

        year = CrossRefDoiMetadataExtractor._extract_crossref_year(message)
        if year is not None:
            meta.year = year
            meta.year_is_guess = False

        url = message.get("URL")
        if isinstance(url, str) and url.strip():
            meta.url = url.strip()

        if not meta.abstract:
            raw_abstract = message.get("abstract")
            if isinstance(raw_abstract, str) and raw_abstract.strip():
                stripped = _JATS_TAG_RE.sub("", raw_abstract)
                meta.abstract = re.sub(r"\s+", " ", stripped).strip()

    @staticmethod
    def _extract_crossref_year(message: dict[str, Any]) -> int | None:
        for key in ("published-print", "published-online", "issued", "created"):
            block = message.get(key)
            if not isinstance(block, dict):
                continue
            date_parts = block.get("date-parts")
            if (
                isinstance(date_parts, list)
                and date_parts
                and isinstance(date_parts[0], list)
                and date_parts[0]
                and isinstance(date_parts[0][0], int)
            ):
                return date_parts[0][0]
        return None


def _letters(text: str) -> str:
    """Reduce a title to its letters and digits, so accents, spacing, and markup do not matter."""
    plain = unicodedata.normalize("NFKD", unescape(_JATS_TAG_RE.sub("", text)))
    return "".join(char for char in plain.casefold() if char.isalnum())
