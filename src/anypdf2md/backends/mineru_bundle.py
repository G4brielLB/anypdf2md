"""Reads the zip bundles that MinerU writes: the Markdown, its images, and where each block is."""

from __future__ import annotations

import json
import zipfile
from collections.abc import Collection
from functools import cached_property
from pathlib import Path
from typing import Any

from pypdfium2 import PdfiumError

from anypdf2md.backends.cli_backend import BackendOutput
from anypdf2md.backends.garbled_lines import restore_garbled_lines
from anypdf2md.backends.light_headings import repair_headings
from anypdf2md.backends.light_text import join_cut_paragraphs, without_running_images
from anypdf2md.backends.mineru_layout import locate_blocks, read_blocks, shared_pages
from anypdf2md.backends.page_parts import only_pages
from anypdf2md.backends.recovery import MissingContentRecovery
from anypdf2md.backends.running_lines import last_copies
from anypdf2md.backends.text_layer import Line, TextLayers
from anypdf2md.config.settings import ConversionConfig, DocumentType

LIGHT_TIER = "flash"
_CONTENT_FILE = "structured_content.json"
_UNKNOWN_PAGES = (
    "MinerU did not tell where the pages of a part of this PDF start, so its page numbers can be "
    "wrong, and text that it left out was not recovered."
)


class BundleReader:
    """Reads the bundles of one PDF into one folder.

    Image names carry the page, so the images of all parts can be together.
    """

    def __init__(self, pdf_path: Path, image_root: Path, config: ConversionConfig) -> None:
        self.pdf_path = pdf_path
        self.image_root = image_root
        self.layers = TextLayers(pdf_path)
        self._config = config

    @cached_property
    def _last_copies(self) -> dict[int, list[Line]]:
        return last_copies(self.layers, minimum=2 if self._keeps_running_text else 1)

    @property
    def _keeps_running_text(self) -> bool:
        return self._config.document_type == DocumentType.GENERAL

    def shared_pages(self, folder: Path) -> dict[int, int]:
        """Return the pages of a bundle that share a paragraph with an earlier one."""
        archive = find_bundle(folder)
        with zipfile.ZipFile(archive) as bundle:
            name = next(n for n in sorted(bundle.namelist()) if n.endswith(".md"))
            source = bundle.read(name).decode("utf-8")
        blocks = read_blocks(read_content(archive)["pages"])
        locate_blocks(source, blocks)
        return shared_pages(blocks)

    def read(
        self, folder: Path, *, repair: bool = False, pages: Collection[int] | None = None
    ) -> BackendOutput | None:
        """Add page markers and recovered content; `repair` also fixes what the light tier does.

        With `pages`, the other pages of the bundle are left out. They must be separable.
        """
        archive = next(iter(sorted(folder.rglob("*.zip"))), None)
        if archive is None:
            return None
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(self.image_root)
            name = next((n for n in sorted(bundle.namelist()) if n.endswith(".md")), None)
            if name is None:
                return None
            source = bundle.read(name).decode("utf-8")
        try:
            return self._complete(source, read_content(archive), repair, pages)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, PdfiumError):
            # Pages are estimated later
            return BackendOutput(source, self.image_root, (_UNKNOWN_PAGES,))

    def _complete(
        self, source: str, content: Any, repair: bool, pages: Collection[int] | None
    ) -> BackendOutput:
        blocks = read_blocks(content["pages"])
        numbers = [int(page["page_idx"]) + 1 for page in content["pages"]]
        if pages is not None:
            numbers = [number for number in numbers if number in pages]
        trust_text_layer = parse_mode(content) == "txt"
        if trust_text_layer:
            source = restore_garbled_lines(source, blocks, self.layers.lines)
        if repair:
            # A logo that is only kept on a page left out would be lost
            others = [block for block in blocks if block.page not in numbers]
            source, blocks = without_running_images(
                source, [block for block in blocks if block.page in numbers], self.image_root
            )
            blocks = sorted([*blocks, *others], key=lambda block: block.page)
            locate_blocks(source, blocks)
            source = join_cut_paragraphs(source, blocks, self.layers.lines)
        locate_blocks(source, blocks)
        recovery = MissingContentRecovery(source, blocks, self.image_root)
        markdown = recovery.run(
            self.pdf_path,
            numbers,
            trust_text_layer=trust_text_layer,
            running_text=self._keeps_running_text,
            layers=self.layers,
            copies=self._last_copies,
        )
        if repair:
            markdown = repair_headings(markdown)
        if pages is not None:
            markdown = only_pages(markdown, pages)
        return BackendOutput(markdown, self.image_root, tuple(recovery.warnings))


def find_bundle(folder: Path) -> Path:
    return next(folder.rglob("*.zip"))


def read_content(archive: Path) -> Any:
    with zipfile.ZipFile(archive) as bundle:
        return json.loads(bundle.read(_CONTENT_FILE))


def parse_mode(content: Any) -> str:
    """Return "txt" or "ocr", as MinerU decided for the document."""
    return str(content.get("extensions", {}).get("mineru", {}).get("parse_mode", ""))
