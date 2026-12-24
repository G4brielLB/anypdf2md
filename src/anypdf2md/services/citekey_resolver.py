"""Prevents different papers that share a citekey from overwriting each other."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from itertools import count
from pathlib import Path
from typing import Any

from anypdf2md.domain.models import Metadata
from anypdf2md.services.file_hash import sha256_of_file


class FilesystemCitekeyResolver:
    """Reuses a citekey for the same paper and suffixes it (`a`, `b`, ...) for a different one.

    General documents often share a title ("Monthly report"), so with `match_bibliography=False`
    only identical files count as the same document.
    """

    def __init__(self, *, match_bibliography: bool = True, separator: str = "") -> None:
        self._match_bibliography = match_bibliography
        self._separator = separator

    def resolve(
        self,
        citekey: str,
        metadata: Metadata,
        source_pdf: Path,
        output_root: Path,
    ) -> str:
        root = output_root.expanduser()
        source_hash = sha256_of_file(source_pdf)
        for candidate in self._candidates(citekey):
            article_dir = root / candidate
            if not self._holds_article(article_dir, candidate):
                return candidate
            if self._is_same_paper(article_dir, metadata, source_pdf, source_hash):
                return candidate
        raise AssertionError("unreachable: candidate citekeys are unbounded")

    def _candidates(self, citekey: str) -> Iterator[str]:
        yield citekey
        for number in count(1):
            suffix = ""
            while number > 0:
                number, remainder = divmod(number - 1, 26)
                suffix = chr(ord("a") + remainder) + suffix
            yield f"{citekey}{self._separator}{suffix}"

    @staticmethod
    def _holds_article(article_dir: Path, citekey: str) -> bool:
        return (article_dir / f"{citekey}.md").exists() or (article_dir / "meta.json").exists()

    def _is_same_paper(
        self,
        article_dir: Path,
        metadata: Metadata,
        source_pdf: Path,
        source_hash: str,
    ) -> bool:
        if source_pdf.resolve().parent == article_dir.resolve():
            return True

        stored = self._read_meta(article_dir / "meta.json")
        if source_hash and stored.get("source_sha256") == source_hash:
            return True
        if not self._match_bibliography:
            return False

        raw_bib = stored.get("metadata")
        bib: dict[str, Any] = raw_bib if isinstance(raw_bib, dict) else {}
        old_doi = str(bib.get("doi") or "").strip().lower()
        new_doi = metadata.doi.strip().lower()
        if old_doi and new_doi:
            return old_doi == new_doi

        old_title = self._normalize_title(str(bib.get("title") or ""))
        return bool(old_title) and old_title == self._normalize_title(metadata.title)

    @staticmethod
    def _read_meta(meta_path: Path) -> dict[str, Any]:
        try:
            data: Any = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _normalize_title(title: str) -> str:
        return re.sub(r"[\W_]+", " ", title).strip().casefold()
