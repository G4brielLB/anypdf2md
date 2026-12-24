"""Pluggable MinerU backend (invokes the isolated `mineru-kit parse` CLI locally)."""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from typing import Any

from anypdf2md.backends.cli_backend import CliBackend
from anypdf2md.page_markers import insert_page_markers

_CONTENT_FILE = "structured_content.json"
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

    def _build_arguments(self, pdf_path: Path, output_dir: Path) -> list[str]:
        arguments = ["parse", str(pdf_path), "--output", str(output_dir), "--pages", "all"]
        arguments += ["--format", "zip"]
        arguments += ["--ocr-mode", "auto" if self._config.enable_ocr else "txt"]
        if self._config.mineru_tier.strip():
            arguments += ["--tier", self._config.mineru_tier.strip()]
        return arguments

    def _read_output(self, output_dir: Path) -> tuple[str, Path] | None:
        """Read the zip bundle, which also tells the page of every block."""
        for archive in sorted(output_dir.rglob("*.zip")):
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(output_dir)
        output = super()._read_output(output_dir)
        if output is None:
            return None
        markdown, image_root = output
        try:
            content: Any = json.loads((image_root / _CONTENT_FILE).read_text(encoding="utf-8"))
            page_starts = find_page_starts(markdown, content["pages"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return markdown, image_root  # Pages are estimated later
        return insert_page_markers(markdown, page_starts), image_root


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
