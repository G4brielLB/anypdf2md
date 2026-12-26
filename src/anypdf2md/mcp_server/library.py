"""Finds the converted documents in the output folder. The files are the only storage."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from pathlib import Path
from statistics import median
from typing import Any

from anypdf2md.mcp_server.document_text import DocumentText
from anypdf2md.mcp_server.errors import UserError
from anypdf2md.services.file_hash import sha256_of_file
from anypdf2md.services.saved_warnings import SavedWarning, read_warnings
from anypdf2md.services.user_edits import recorded_hashes, was_edited

_ID_LENGTH = 12
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_FIGURE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}


def document_id_of(sha256: str) -> str:
    """The content of the PDF gives its id, so it is the same after a restart or a rename."""
    return sha256[:_ID_LENGTH]


@dataclass(frozen=True)
class StoredDocument:
    """One folder written by a conversion. `meta` can have been edited by the user."""

    document_id: str
    folder: Path
    note_path: Path
    meta: dict[str, Any]

    @property
    def title(self) -> str:
        metadata = self.meta.get("metadata")
        title = metadata.get("title") if isinstance(metadata, dict) else None
        return str(title or self.folder.name)

    @property
    def file_name(self) -> str:
        return re.split(r"[\\/]", str(self.meta.get("source_pdf") or self.folder.name))[-1]

    @property
    def page_count(self) -> int:
        return _number(self.meta.get("page_count"))

    @property
    def backend(self) -> str:
        return str(self.meta.get("backend") or "unknown")

    @property
    def generated_at(self) -> str:
        return str(self.meta.get("generated_at") or "")

    @cached_property
    def warnings(self) -> list[SavedWarning] | None:
        return read_warnings(self.meta)

    @cached_property
    def text(self) -> DocumentText:
        return DocumentText(self.note_path.read_text(encoding="utf-8-sig"), self.page_count)

    @cached_property
    def was_edited(self) -> bool:
        return was_edited(self.note_path, recorded_hashes(self.folder / "meta.json"))

    @property
    def reviewed_by_llm(self) -> bool:
        return self.meta.get("reviewed_by_llm") is True

    @cached_property
    def continued_pages(self) -> set[int]:
        """Pages whose text was joined to a paragraph of the page before."""
        stored = self.meta.get("continued_pages")
        return {_number(item) for item in stored} if isinstance(stored, list) else set()

    @property
    def pdf_path(self) -> Path | None:
        path = self.note_path.with_suffix(".pdf")
        return path if path.is_file() else None

    def has_original_pdf(self) -> bool:
        """Tell whether the PDF next to the text, or behind its link, is still the converted one."""
        if self.pdf_path is None:
            return False
        recorded = recorded_hashes(self.folder / "meta.json").get(self.pdf_path.name)
        known = {str(self.meta.get("source_sha256")), recorded}
        return sha256_of_file(self.pdf_path) in known

    def is_newer_than(self, moment: str) -> bool:
        """`moment` has the format of `generated_at`."""
        try:
            return datetime.fromisoformat(self.generated_at) >= datetime.fromisoformat(moment)
        except (TypeError, ValueError):
            return False

    def figure_paths(self) -> dict[str, Path]:
        """List the figures by name. A name is only looked up here, never joined to a path."""
        folder = self.folder / "figures"
        if folder.is_symlink() or not folder.is_dir():
            return {}
        return {
            path.name: path
            for path in sorted(folder.iterdir())
            if path.suffix.lower() in _FIGURE_SUFFIXES and path.is_file() and not path.is_symlink()
        }


class DocumentLibrary:
    """Reads the folder on every call, because the user can move, edit, or delete documents."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def documents(self) -> list[StoredDocument]:
        """Return one entry per PDF, newest first."""
        newest: dict[str, StoredDocument] = {}
        for document in sorted(self._scan(), key=lambda item: item.generated_at, reverse=True):
            newest.setdefault(document.document_id, document)
        return list(newest.values())

    def find(self, document_id: str) -> StoredDocument | None:
        wanted = document_id.strip().lower()
        return next((item for item in self.documents() if item.document_id == wanted), None)

    def get(self, document_id: str) -> StoredDocument:
        document = self.find(document_id)
        if document is None:
            raise UserError(
                f"There is no converted document with the id '{document_id[:40]}'. Use "
                "list_documents to see the available ones. If its folder was deleted or moved, "
                "convert the PDF again with convert_pdf."
            )
        return document

    def seconds_per_page(self, backend: str) -> float | None:
        """Return the usual speed of this computer, from earlier conversions."""
        speeds = [
            float(elapsed) / item.page_count
            for item in self._scan()
            if item.backend == backend
            and item.page_count
            and isinstance(elapsed := item.meta.get("elapsed_seconds"), int | float)
        ]
        return median(speeds) if speeds else None

    def _scan(self) -> Iterator[StoredDocument]:
        try:
            folders = [
                item
                for item in self.root.iterdir()
                if not (item.is_symlink() or item.name.startswith("."))
            ]
        except (FileNotFoundError, NotADirectoryError):
            return
        for folder in folders:
            document = _read_folder(folder)
            if document is not None:
                yield document


def _read_folder(folder: Path) -> StoredDocument | None:
    try:
        meta: Any = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    sha256 = str(meta.get("source_sha256") or "")
    # The folder can have been renamed, but not the file inside it
    names = {f"{folder.name}.md", f"{meta.get('citekey')}.md"}
    note = next((path for path in sorted(folder.glob("*.md")) if path.name in names), None)
    if note is None or note.is_symlink() or not _SHA256_RE.fullmatch(sha256):
        return None
    return StoredDocument(document_id_of(sha256), folder, note, meta)


def sha256_of_pdf(path: Path) -> str:
    try:
        digest = sha256_of_file(path)
    except OSError:
        digest = ""
    if not digest:
        raise UserError(
            f"The file '{path.name}' could not be read. Check that it is still there and that it "
            "is not open in another program, then try again."
        )
    return digest


def _number(value: object) -> int:
    return value if isinstance(value, int) and value > 0 else 0
