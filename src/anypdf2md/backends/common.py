"""Shared helpers for PDF conversion backends."""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from pypdf import PdfReader

from anypdf2md.domain.models import Figure, Metadata, Page, Section, Table
from anypdf2md.metadata.author_names import split_authors
from anypdf2md.text_patterns import HEADING_RE, MATH_RE, find_own_doi

# No word boundaries: dates come as "D:20240501..." and file names as "paper2024v2"
_EMBEDDED_YEAR_RE = re.compile(r"(19\d{2}|20\d{2})")
_WEB_ADDRESS_RE = re.compile(r"https?:/|www\.", re.IGNORECASE)
_MARKUP_RE = re.compile(r"</\w+>")
_MD_TABLE_RE = re.compile(
    r"(?:^\|.+\|\s*\n^\|[\s:|-]+\|\s*\n(?:^\|.+\|\s*(?:\n|$))*)",
    re.MULTILINE,
)
_HTML_TABLE_RE = re.compile(r"<table\b[\s\S]*?</table>", re.IGNORECASE)
_IMAGE_LINK_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
_DATA_URI_RE = re.compile(
    r"^data:image/([A-Za-z0-9.+-]+);base64,(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_FIGURE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"})


def parse_sections_from_markdown(markdown: str) -> list[Section]:
    """Extract Markdown headings into Section domain objects."""
    sections: list[Section] = []
    for match in HEADING_RE.finditer(markdown):
        level = len(match.group(1))
        title = match.group(2).strip()
        if title:
            sections.append(Section(title=title, level=level, page_number=1))
    return sections


def parse_tables_from_markdown(markdown: str) -> list[Table]:
    """Detect Markdown and HTML tables embedded in backend output."""
    tables: list[Table] = []
    idx = 0
    for match in _MD_TABLE_RE.finditer(markdown):
        block = match.group(0).strip()
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        idx += 1
        cols = max(len([c for c in lines[0].strip("|").split("|")]), 0)
        tables.append(
            Table(
                table_id=f"table_{idx}",
                page_number=1,
                markdown=block,
                row_count=len(lines) - 1,
                col_count=cols,
            )
        )

    for match in _HTML_TABLE_RE.finditer(markdown):
        html = match.group(0).strip()
        idx += 1
        has_merged = bool(re.search(r"\b(?:colspan|rowspan)\s*=", html, re.IGNORECASE))
        row_count = len(re.findall(r"<tr\b", html, re.IGNORECASE))
        tables.append(
            Table(
                table_id=f"table_{idx}",
                page_number=1,
                html=html,
                has_merged_cells=has_merged,
                row_count=row_count,
            )
        )
    return tables


def _find_backend_image(search_root: Path, raw_target: str) -> Path | None:
    """Locate an image produced by the backend, never following links outside its output."""
    root = search_root.resolve()
    target_name = Path(raw_target).name
    same_name = (path for path in root.rglob("*") if path.name == target_name)
    for path in (root / raw_target, *same_name):
        try:
            resolved = path.resolve()
            if (
                resolved.is_relative_to(root)
                and resolved.suffix.lower() in _FIGURE_SUFFIXES
                and resolved.is_file()
            ):
                return resolved
        except (OSError, ValueError):
            continue
    return None


def collect_and_rewrite_figures(
    markdown: str,
    search_root: Path,
    *,
    extract_figures: bool,
) -> tuple[str, list[Figure]]:
    """Collect image files referenced in Markdown and rewrite links to `figures/<name>`."""
    if not extract_figures:
        return markdown, []

    figures: list[Figure] = []
    seen_targets: dict[str, str] = {}
    counter = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal counter
        alt = match.group(1).strip()
        raw_target = match.group(2).strip()
        if raw_target.startswith(("http://", "https://")):
            return match.group(0)

        data_match = _DATA_URI_RE.match(raw_target)
        if data_match:
            mime_subtype = data_match.group(1).lower()
            ext_map = {"jpeg": ".jpg", "jpg": ".jpg", "png": ".png", "webp": ".webp", "gif": ".gif"}
            ext = ext_map.get(mime_subtype, ".png")
            try:
                img_bytes = base64.b64decode(data_match.group(2).strip())
            except Exception:
                return match.group(0)
            counter += 1
            new_name = f"fig_{counter:03d}{ext}"
            figures.append(
                Figure(
                    figure_id=f"fig_{counter:03d}",
                    page_number=1,
                    filename=new_name,
                    image_bytes=img_bytes,
                    caption=alt,
                )
            )
            return f"![{alt or f'fig_{counter:03d}'}](figures/{new_name})"

        if raw_target in seen_targets:
            return f"![{alt}](figures/{seen_targets[raw_target]})"

        candidate = _find_backend_image(search_root, raw_target)
        if candidate is None:
            return match.group(0)

        counter += 1
        ext = candidate.suffix.lower()
        new_name = f"fig_{counter:03d}{ext}"
        seen_targets[raw_target] = new_name
        figures.append(
            Figure(
                figure_id=f"fig_{counter:03d}",
                page_number=1,
                filename=new_name,
                image_bytes=candidate.read_bytes(),
                caption=alt,
            )
        )
        return f"![{alt or f'fig_{counter:03d}'}](figures/{new_name})"

    rewritten = _IMAGE_LINK_RE.sub(_replace, markdown)
    return rewritten, figures


def extract_basic_metadata(
    pdf_path: Path,
    markdown: str,
    sections: list[Section],
) -> tuple[Metadata, int]:
    """Read embedded PDF metadata and page count, combined with Markdown hints."""
    pdf_title = ""
    authors: list[str] = []
    keywords: list[str] = []
    year: int | None = None
    year_is_guess = False
    page_count = count_pages(pdf_path)

    try:
        reader = PdfReader(str(pdf_path))
        raw_meta: Any = reader.metadata or {}
        pdf_title = str(raw_meta.get("/Title") or "").strip()
        raw_author = str(raw_meta.get("/Author") or "").strip()
        if _WEB_ADDRESS_RE.match(pdf_title):
            # Printed from a browser: the author is the owner of the computer
            pdf_title = raw_author = ""
        authors = split_authors(raw_author)
        raw_keywords = str(raw_meta.get("/Keywords") or "").strip()
        if _MARKUP_RE.search(raw_keywords):
            raw_keywords = ""  # Some archives store a whole XML record here
        keywords = [k.strip() for k in re.split(r"[;,]", raw_keywords) if k.strip()]
        creation = str(raw_meta.get("/CreationDate") or "")
        year_match = _EMBEDDED_YEAR_RE.search(creation)
        if year_match:
            year = int(year_match.group(1))
            year_is_guess = True
    except Exception:
        pass

    if year is None:
        stem_match = _EMBEDDED_YEAR_RE.search(pdf_path.stem)
        if stem_match:
            year = int(stem_match.group(1))

    title = pdf_title or (sections[0].title if sections else pdf_path.stem)
    metadata = Metadata(
        title=title,
        authors=authors,
        year=year,
        year_is_guess=year_is_guess,
        doi=find_own_doi(markdown),
        keywords=keywords,
    )
    return metadata, page_count


def count_pages(pdf_path: Path) -> int:
    """Return the number of pages, or 1 when the file cannot be read.

    Everything that chooses pages must count with the same library: pypdf cannot open some
    encrypted PDFs that the converters read.
    """
    try:
        with pdfium.PdfDocument(pdf_path) as pdf:
            return max(len(pdf), 1)
    except (OSError, pdfium.PdfiumError):
        return 1


def build_summary_pages(
    markdown: str,
    page_count: int,
    *,
    has_tables: bool,
    has_figures: bool,
) -> list[Page]:
    """Build Page entries when a CLI backend only emits document-level Markdown."""
    has_equations = bool(MATH_RE.search(markdown))
    if page_count <= 1:
        return [
            Page(
                page_number=1,
                markdown=markdown,
                confidence=1.0 if len(markdown.strip()) >= 80 else 0.5,
                has_tables=has_tables,
                has_figures=has_figures,
                has_equations=has_equations,
                char_count=len(markdown),
            )
        ]

    avg_chars = len(markdown) // page_count
    pages: list[Page] = []
    for idx in range(1, page_count + 1):
        pages.append(
            Page(
                page_number=idx,
                markdown=markdown if idx == 1 else "",
                confidence=1.0 if avg_chars >= 80 else 0.5,
                has_tables=has_tables and idx == 1,
                has_figures=has_figures and idx == 1,
                has_equations=has_equations and idx == 1,
                char_count=avg_chars,
            )
        )
    return pages
