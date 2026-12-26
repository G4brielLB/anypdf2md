"""Pluggable MinerU backend (invokes the isolated `mineru-kit parse` CLI locally)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from collections.abc import Sequence
from itertools import groupby
from pathlib import Path
from typing import Any

from pypdfium2 import PdfiumError

from anypdf2md.backends.child_env import converter_env
from anypdf2md.backends.cli_backend import BackendOutput, CliBackend
from anypdf2md.backends.common import count_pages
from anypdf2md.backends.memory_plan import MemoryProfile, memory_notices, plan_page_ranges
from anypdf2md.backends.mineru_layout import locate_blocks, read_blocks
from anypdf2md.backends.page_triage import (
    format_pages,
    join_cut_paragraphs,
    plain_page_candidates,
    plain_pages,
    without_running_images,
)
from anypdf2md.backends.recovery import MissingContentRecovery
from anypdf2md.config.settings import DocumentType
from anypdf2md.page_markers import join_page_ranges, marked_page, split_marked_pages

_CONTENT_FILE = "structured_content.json"
# Measured with MinerU 4.4.6 on Apple Silicon: peaks of 3.5 to 4.6 GB for 7 to 9 pages,
# 5.3 GB for 18, and 6.4 GB for 36.
# The "flash" tier uses no models and stays under 0.5 GB.
_MEMORY = MemoryProfile(base_gb=3.8, per_page_gb=0.1)
_LIGHT_TIER = "flash"
# With fewer plain pages than this, reading them apart costs more time than it saves
_MIN_PLAIN_SHARE = 0.5
_PLAIN_DIR = "plain"
# Older versions stop at the first page with a stamp when they run with PyTorch 2.16:
# https://github.com/opendatalab/MinerU/issues/5892
_MINIMUM_VERSION = (4, 5, 2)
_VERSION_RE = re.compile(r"MinerU version:\s*(\d+)\.(\d+)\.(\d+)")
_VERSION_TIMEOUT_SECONDS = 60


class MinerUBackend(CliBackend):
    """Delegates extraction to the local `mineru-kit` CLI."""

    label = "MinerU"
    install_hint = 'uv tool install --python 3.12 "mineru>=4.5.2"'
    models_hint = "mineru-kit models download --tier standard --source huggingface"

    @property
    def name(self) -> str:
        return "mineru"

    @property
    def _executable(self) -> str:
        return self._config.mineru_cmd.strip() or "mineru-kit"

    def preflight(self, pdf_path: Path) -> list[str]:
        if self._tier == _LIGHT_TIER:
            return []
        page_count = count_pages(pdf_path)
        page_count -= len(self._candidates(pdf_path, page_count))
        if page_count <= 0:
            return []
        ranges = plan_page_ranges(page_count, _MEMORY, self._config)
        return memory_notices(ranges, _MEMORY, self.label)

    @property
    def _tier(self) -> str:
        return self._config.mineru_tier.strip()

    def _extract(self, executable: str, pdf_path: Path, output_dir: Path) -> None:
        self._require_supported_version(executable)
        page_count = count_pages(pdf_path)
        plain = self._extract_plain_pages(executable, pdf_path, output_dir / _PLAIN_DIR, page_count)
        if plain:
            pages = [number for number in range(1, page_count + 1) if number not in plain]
            # Most of the document has a text layer, so the other pages are not judged alone
            self._extract_pages(executable, pdf_path, output_dir, pages, "txt")
        else:
            self._extract_whole(executable, pdf_path, output_dir, page_count)

    def _extract_whole(
        self, executable: str, pdf_path: Path, output_dir: Path, page_count: int
    ) -> None:
        """Read every page with the configured tier."""
        pages = list(range(1, page_count + 1))
        if self._tier == _LIGHT_TIER or len(self._parts(pages)) <= 1:
            super()._extract(executable, pdf_path, output_dir)
            return
        ocr_mode = self._detect_ocr_mode(executable, pdf_path)
        self._extract_pages(executable, pdf_path, output_dir, pages, ocr_mode)

    def _parts(self, pages: Sequence[int]) -> list[Sequence[int]]:
        """Divide the pages into groups that fit in the memory."""
        if not pages:
            return []
        ranges = plan_page_ranges(len(pages), _MEMORY, self._config)
        return [pages[start - 1 : end] for start, end in ranges]

    def _extract_pages(
        self,
        executable: str,
        pdf_path: Path,
        output_dir: Path,
        pages: Sequence[int],
        ocr_mode: str,
    ) -> None:
        for part in self._parts(pages):
            part_dir = output_dir / f"part_{part[0]:05}"
            arguments = self._parse_arguments(
                pdf_path, part_dir, format_pages(part), ocr_mode, self._tier
            )
            self._run([executable, *arguments])

    def _candidates(self, pdf_path: Path, page_count: int) -> list[int]:
        """Return the pages that may not need the AI models, when they are worth reading apart."""
        if not self._config.mineru_fast_plain_pages or self._tier == _LIGHT_TIER:
            return []
        try:
            candidates = plain_page_candidates(pdf_path)
        except (OSError, PdfiumError):
            return []
        return candidates if _are_enough(candidates, page_count) else []

    def _extract_plain_pages(
        self, executable: str, pdf_path: Path, output_dir: Path, page_count: int
    ) -> set[int]:
        """Read the plain pages with the light tier, and return which ones they are.

        It only saves time: when anything goes wrong, the configured tier reads every page.
        """
        pages = self._candidates(pdf_path, page_count)
        while _are_enough(pages, page_count):
            shutil.rmtree(output_dir, ignore_errors=True)
            arguments = self._parse_arguments(
                pdf_path, output_dir, format_pages(pages), self._ocr_mode, _LIGHT_TIER
            )
            try:
                self._run([executable, *arguments])
                content = _read_content(next(output_dir.rglob("*.zip")))
                if _parse_mode(content) != "txt":
                    break
                found = set(plain_pages(read_blocks(content["pages"]), pdf_path))
            except Exception:
                break
            confirmed = [page for page in pages if page in found]
            if confirmed == pages:
                return set(pages)
            # Read again without the others, which may share a paragraph with the plain ones
            pages = confirmed
        shutil.rmtree(output_dir, ignore_errors=True)
        return set()

    def _require_supported_version(self, executable: str) -> None:
        version = installed_version(executable)
        if version is None or version >= _MINIMUM_VERSION:
            return
        found, minimum = (".".join(map(str, item)) for item in (version, _MINIMUM_VERSION))
        raise RuntimeError(
            f"MinerU {found} is too old: version {minimum} or newer is required. "
            f"Update it with `{self.install_hint}`, "
            f"then download its new models with `{self.models_hint}`."
        )

    def _detect_ocr_mode(self, executable: str, pdf_path: Path) -> str:
        """Ask MinerU once for the whole PDF; alone, a part with few words may be sent to OCR."""
        if self._ocr_mode != "auto":
            return self._ocr_mode
        with tempfile.TemporaryDirectory(prefix="anypdf2md_ocr_mode_") as tmp_dir:
            arguments = self._parse_arguments(pdf_path, Path(tmp_dir), "all", "auto", _LIGHT_TIER)
            try:
                self._run([executable, *arguments])
                mode = _parse_mode(_read_content(next(Path(tmp_dir).rglob("*.zip"))))
            except Exception:  # Only an improvement: without it, MinerU decides for each part
                return "auto"
        return mode if mode in {"txt", "ocr"} else "auto"

    @property
    def _ocr_mode(self) -> str:
        return "auto" if self._config.enable_ocr else "txt"

    def _build_arguments(self, pdf_path: Path, output_dir: Path) -> list[str]:
        return self._parse_arguments(pdf_path, output_dir, "all", self._ocr_mode, self._tier)

    @staticmethod
    def _parse_arguments(
        pdf_path: Path, output_dir: Path, pages: str, ocr_mode: str, tier: str
    ) -> list[str]:
        arguments = ["parse", str(pdf_path), "--output", str(output_dir), "--pages", pages]
        arguments += ["--format", "zip", "--ocr-mode", ocr_mode]
        return [*arguments, "--tier", tier] if tier else arguments

    def _read_output(self, output_dir: Path, pdf_path: Path) -> BackendOutput | None:
        """Read one zip bundle per part; image names carry the page, so they never collide."""
        has_plain_pages = (output_dir / _PLAIN_DIR).is_dir()
        merged_dir = output_dir / "merged"
        parts: list[str] = []
        warnings: list[str] = []
        for archive in sorted(output_dir.rglob("*.zip")):
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(merged_dir)
            output = self._read_bundle(merged_dir, pdf_path)
            if output is None:
                return None
            parts.append(output.markdown)
            warnings += output.warnings
        if not parts:
            return None
        if has_plain_pages:
            ordered = _in_page_order(parts)
            if ordered is None:
                return self._read_whole(output_dir, pdf_path)
            parts = ordered
        return BackendOutput(join_page_ranges(parts), merged_dir, tuple(warnings))

    def _read_whole(self, output_dir: Path, pdf_path: Path) -> BackendOutput | None:
        """Start again with one tier, since pages of unknown position cannot be put in order."""
        whole_dir = output_dir / "whole"
        executable = self._resolve_executable() or self._executable
        self._extract_whole(executable, pdf_path, whole_dir, count_pages(pdf_path))
        return self._read_output(whole_dir, pdf_path)

    def _read_bundle(self, folder: Path, pdf_path: Path) -> BackendOutput | None:
        """Add page markers and recovered content, since the bundle tells where every block is."""
        output = super()._read_output(folder, pdf_path)
        if output is None:
            return None
        try:
            content: Any = json.loads((folder / _CONTENT_FILE).read_text(encoding="utf-8"))
            blocks = read_blocks(content["pages"])
            source = output.markdown
            is_plain_part = _is_light(content) and self._tier != _LIGHT_TIER
            if is_plain_part:
                source, blocks = without_running_images(source, blocks)
            locate_blocks(source, blocks)
            recovery = MissingContentRecovery(source, blocks, folder)
            markdown = recovery.run(
                pdf_path,
                [int(page["page_idx"]) + 1 for page in content["pages"]],
                trust_text_layer=_parse_mode(content) == "txt",
                running_text=self._config.document_type == DocumentType.GENERAL,
            )
            if is_plain_part:
                markdown = join_cut_paragraphs(markdown)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, PdfiumError):
            return output  # Pages are estimated later
        return output._replace(markdown=markdown, warnings=tuple(recovery.warnings))


def installed_version(executable: str) -> tuple[int, int, int] | None:
    """Return the MinerU version, or nothing when it cannot be read, which never blocks a PDF."""
    try:
        proc = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=_VERSION_TIMEOUT_SECONDS,
            env=converter_env(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(proc.stdout or "")
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def _parse_mode(content: Any) -> str:
    """Return "txt" or "ocr", as MinerU decided for the document."""
    return str(content.get("extensions", {}).get("mineru", {}).get("parse_mode", ""))


def _are_enough(plain: Sequence[int], page_count: int) -> bool:
    return bool(plain) and len(plain) >= page_count * _MIN_PLAIN_SHARE


def _read_content(archive: Path) -> Any:
    with zipfile.ZipFile(archive) as bundle:
        return json.loads(bundle.read(_CONTENT_FILE))


def _in_page_order(parts: Sequence[str]) -> list[str] | None:
    """Interleave the pages of all parts, or return nothing when the page of a text is unknown."""
    pages: list[tuple[int, int, str]] = []
    for index, part in enumerate(parts):
        for text in split_marked_pages(part):
            number = marked_page(text)
            if number is None:
                return None
            pages.append((number, index, text))
    pages.sort(key=lambda page: page[:2])
    # MinerU already joined the paragraphs between pages of the same part
    return [
        "\n\n".join(text.strip() for _, _, text in group)
        for _, group in groupby(pages, key=lambda page: page[1])
    ]


def _is_light(content: Any) -> bool:
    return bool(content.get("extensions", {}).get("mineru", {}).get("tier") == _LIGHT_TIER)
