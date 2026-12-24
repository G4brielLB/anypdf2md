"""Pluggable MinerU backend (invokes the isolated `mineru-kit parse` CLI locally)."""

from __future__ import annotations

import json
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from anypdf2md.backends.cli_backend import CliBackend
from anypdf2md.backends.common import count_pages
from anypdf2md.backends.memory_plan import MemoryProfile, memory_notices, plan_page_ranges
from anypdf2md.page_markers import insert_page_markers, join_page_ranges

_CONTENT_FILE = "structured_content.json"
# Measured with MinerU 4.4.6 on Apple Silicon: peaks of 3.5 to 4.6 GB for 7 to 9 pages,
# 5.3 GB for 18, and 6.4 GB for 36.
# The "flash" tier uses no models and stays under 0.5 GB.
_MEMORY = MemoryProfile(base_gb=3.8, per_page_gb=0.1)
_LIGHT_TIER = "flash"
# What may come before the text of a block that starts a paragraph or heading
_BLOCK_START_RE = re.compile(r"(?:\A|\n\n)(?:#{1,6} )?\Z")


class MinerUBackend(CliBackend):
    """Delegates extraction to the local `mineru-kit` CLI."""

    label = "MinerU"
    install_hint = "uv tool install --python 3.12 mineru"

    @property
    def name(self) -> str:
        return "mineru"

    @property
    def _executable(self) -> str:
        return self._config.mineru_cmd.strip() or "mineru-kit"

    def preflight(self, pdf_path: Path) -> list[str]:
        if self._config.mineru_tier.strip() == _LIGHT_TIER:
            return []
        return memory_notices(self._page_ranges(pdf_path), _MEMORY, self.label)

    def _page_ranges(self, pdf_path: Path) -> list[tuple[int, int]]:
        page_count = count_pages(pdf_path)
        if self._config.mineru_tier.strip() == _LIGHT_TIER:
            return [(1, page_count)]
        return plan_page_ranges(page_count, _MEMORY, self._config)

    def _extract(self, executable: str, pdf_path: Path, output_dir: Path) -> None:
        ranges = self._page_ranges(pdf_path)
        if len(ranges) == 1:
            super()._extract(executable, pdf_path, output_dir)
            return
        ocr_mode = self._detect_ocr_mode(executable, pdf_path)
        tier = self._config.mineru_tier.strip()
        for start, end in ranges:
            part_dir = output_dir / f"part_{start:05}"
            arguments = self._parse_arguments(pdf_path, part_dir, f"{start}-{end}", ocr_mode, tier)
            self._run([executable, *arguments])

    def _detect_ocr_mode(self, executable: str, pdf_path: Path) -> str:
        """Ask MinerU once for the whole PDF; alone, a part with few words may be sent to OCR."""
        if self._ocr_mode != "auto":
            return self._ocr_mode
        with tempfile.TemporaryDirectory(prefix="anypdf2md_ocr_mode_") as tmp_dir:
            arguments = self._parse_arguments(pdf_path, Path(tmp_dir), "all", "auto", _LIGHT_TIER)
            try:
                self._run([executable, *arguments])
                archive = next(Path(tmp_dir).rglob("*.zip"))
                with zipfile.ZipFile(archive) as bundle:
                    content: Any = json.loads(bundle.read(_CONTENT_FILE))
                mode = content["extensions"]["mineru"]["parse_mode"]
            except Exception:  # Only an improvement: without it, MinerU decides for each part
                return "auto"
        return mode if mode in {"txt", "ocr"} else "auto"

    @property
    def _ocr_mode(self) -> str:
        return "auto" if self._config.enable_ocr else "txt"

    def _build_arguments(self, pdf_path: Path, output_dir: Path) -> list[str]:
        return self._parse_arguments(
            pdf_path, output_dir, "all", self._ocr_mode, self._config.mineru_tier.strip()
        )

    @staticmethod
    def _parse_arguments(
        pdf_path: Path, output_dir: Path, pages: str, ocr_mode: str, tier: str
    ) -> list[str]:
        arguments = ["parse", str(pdf_path), "--output", str(output_dir), "--pages", pages]
        arguments += ["--format", "zip", "--ocr-mode", ocr_mode]
        return [*arguments, "--tier", tier] if tier else arguments

    def _read_output(self, output_dir: Path) -> tuple[str, Path] | None:
        """Read one zip bundle per part; image names carry the page, so they never collide."""
        merged_dir = output_dir / "merged"
        parts: list[str] = []
        for archive in sorted(output_dir.rglob("*.zip")):
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(merged_dir)
            markdown = self._read_bundle(merged_dir)
            if markdown is None:
                return None
            parts.append(markdown)
        return (join_page_ranges(parts), merged_dir) if parts else None

    def _read_bundle(self, folder: Path) -> str | None:
        """Return the Markdown with markers, since the bundle tells the page of every block."""
        output = super()._read_output(folder)
        if output is None:
            return None
        markdown, _ = output
        try:
            content: Any = json.loads((folder / _CONTENT_FILE).read_text(encoding="utf-8"))
            page_starts = find_page_starts(markdown, content["pages"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return markdown  # Pages are estimated later
        return insert_page_markers(markdown, page_starts)


def find_page_starts(markdown: str, pages: list[dict[str, Any]]) -> dict[int, int]:
    """Locate the first block of each page, using only blocks that appear once in the Markdown.

    A paragraph that continues on the next page is a single block, so it stays on the page where
    it begins.
    """
    starts: dict[int, int] = {}
    previous = -1
    for page in pages:
        index = int(page["page_idx"])
        offsets = (
            _unique_block_offset(markdown, text)
            for block in page["blocks"]
            for text in _block_texts(block)
        )
        start = min((o for o in offsets if o is not None and o > previous), default=None)
        if start is not None:
            starts[index + 1] = previous = start
    return starts


def _block_texts(block: dict[str, Any]) -> list[str]:
    """Return every piece of a block that may open a page: text, image, or caption."""
    texts = [block.get("content"), *(c.get("content") for c in block.get("captions", []))]
    if block.get("image_source"):
        texts.append(f"![]({block['image_source']})")
    return [text.strip() for text in texts if isinstance(text, str) and text.strip()]


def _unique_block_offset(markdown: str, text: str) -> int | None:
    offset = markdown.find(text)
    if offset < 0 or markdown.find(text, offset + 1) >= 0:
        return None
    prefix = _BLOCK_START_RE.search(markdown, max(0, offset - 9), offset)
    if prefix is None:
        return None
    return offset - len(prefix.group(0).lstrip("\n"))
