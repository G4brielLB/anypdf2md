"""Expands files and folders into the list of PDFs to convert."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path


def collect_pdfs(inputs: Iterable[Path], *, recursive: bool = False) -> list[Path]:
    """Return unique PDFs in a stable order. Missing files are kept so they get reported.

    Folders written by a previous conversion are skipped, otherwise converting a folder twice
    would also convert its own output.
    """
    found: dict[Path, None] = {}
    for raw in inputs:
        path = raw.expanduser()
        if not path.is_dir():
            found.setdefault(path.resolve())
            continue
        for candidate in sorted(path.rglob("*") if recursive else path.iterdir()):
            if (
                candidate.suffix.lower() == ".pdf"
                and not candidate.name.startswith(".")
                and candidate.is_file()
                and not _is_converted_folder(candidate.parent)
            ):
                found.setdefault(candidate.resolve())
    return list(found)


def _is_converted_folder(folder: Path) -> bool:
    return (folder / "meta.json").is_file() and (folder / "conversion-report.md").is_file()
