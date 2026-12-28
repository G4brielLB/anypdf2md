"""Pluggable MinerU backend (invokes the isolated `mineru-kit parse` CLI locally)."""

from __future__ import annotations

import re
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from pypdfium2 import PdfiumError

from anypdf2md.backends.child_env import converter_env
from anypdf2md.backends.cli_backend import BackendOutput, CliBackend
from anypdf2md.backends.common import count_pages
from anypdf2md.backends.memory_plan import (
    MemoryProfile,
    fits_in_memory,
    memory_notices,
    plan_page_ranges,
)
from anypdf2md.backends.mineru_bundle import (
    LIGHT_TIER,
    BundleReader,
    find_bundle,
    parse_mode,
    read_content,
)
from anypdf2md.backends.mineru_device import has_usable_gpu
from anypdf2md.backends.mineru_layout import read_blocks
from anypdf2md.backends.page_parts import (
    PagePart,
    format_pages,
    in_page_order,
    separable_pages,
)
from anypdf2md.backends.page_triage import has_scans_with_text, plain_page_candidates, plain_pages
from anypdf2md.config.settings import FastPlainPages
from anypdf2md.page_markers import join_page_ranges
from anypdf2md.pdf_pages import is_blank_page

# Measured with MinerU 4.4.6 on Apple Silicon: peaks of 3.5 to 4.6 GB for 7 to 9 pages,
# 5.3 GB for 18, and 6.4 GB for 36.
# The "flash" tier reads the text layer without models and stays under 0.5 GB. Only for pages in
# doubt, or with letters that the PDF does not define, it loads the small models of "basic".
_MEMORY = MemoryProfile(base_gb=3.8, per_page_gb=0.1)
# With fewer plain pages than this, reading them apart costs more time than it saves
_MIN_PLAIN_SHARE = 0.5
_MAX_LIGHT_RUNS = 2
CPU_TIER = "basic"
# Older versions stop at the first page with a stamp when they run with PyTorch 2.16:
# https://github.com/opendatalab/MinerU/issues/5892
MINIMUM_VERSION = (4, 5, 2)
_VERSION_RE = re.compile(r"MinerU version:\s*(\d+)\.(\d+)\.(\d+)")
_VERSION_TIMEOUT_SECONDS = 60


class _Run(NamedTuple):
    """One execution of MinerU: the pages to take from it, and where it wrote them."""

    pages: Sequence[int]
    folder: Path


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
        if self._tier == LIGHT_TIER:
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

    @property
    def _full_tier(self) -> str:
        """Return the tier for the pages that need models.

        Without a choice, MinerU always uses "standard". Its language model needs a GPU: on a CPU,
        it took 17 times longer than "basic".
        """
        if self._tier or self._has_gpu():
            return self._tier
        return CPU_TIER

    def _has_gpu(self) -> bool | None:
        return has_usable_gpu(self._resolve_executable() or self._executable)

    def _extract(self, executable: str, pdf_path: Path, output_dir: Path) -> BackendOutput | None:
        self._require_supported_version(executable)
        reader = BundleReader(pdf_path, output_dir / "merged", self._config)
        page_count = count_pages(pdf_path)
        output = self._extract_in_two_tiers(executable, reader, output_dir, page_count)
        if output is None:
            output = self._extract_whole(executable, reader, output_dir / "whole", page_count)
        return output

    def _extract_in_two_tiers(
        self, executable: str, reader: BundleReader, output_dir: Path, page_count: int
    ) -> BackendOutput | None:
        """Read the plain pages with the light tier and the others with the configured one.

        It returns nothing when there are few plain pages, or when any page could be out of place.
        """
        plain = self._extract_plain_pages(executable, reader, output_dir, page_count)
        if plain is None:
            return None
        others = [number for number in range(1, page_count + 1) if number not in plain.pages]
        # Pages with few words are not judged alone, but the text layer of a scan may be wrong
        ocr_mode = (
            self._detect_ocr_mode(executable, reader.pdf_path)
            if has_scans_with_text(reader.pdf_path, others, reader.layers)
            else "txt"
        )
        runs = [
            plain,
            *self._extract_pages(executable, reader.pdf_path, output_dir, others, ocr_mode),
        ]
        parts: list[PagePart] = []
        warnings: list[str] = []
        for run in runs:
            is_plain = run is plain
            output = reader.read(run.folder, repair=is_plain, pages=run.pages if is_plain else None)
            if output is None:
                return None
            try:
                shared = reader.shared_pages(run.folder)
            except Exception:  # Without the place of each page, nothing can be put together
                return None
            shared = {page: first for page, first in shared.items() if page in run.pages}
            parts.append(PagePart(run.pages, output.markdown, shared))
            warnings += output.warnings
        ordered = in_page_order(
            parts, page_count, lambda number: is_blank_page(reader.pdf_path, number)
        )
        if ordered is None:
            return None
        return BackendOutput(join_page_ranges(ordered), reader.image_root, tuple(warnings))

    def _extract_whole(
        self, executable: str, reader: BundleReader, output_dir: Path, page_count: int
    ) -> BackendOutput | None:
        """Read every page with the configured tier."""
        pages = list(range(1, page_count + 1))
        if self._tier == LIGHT_TIER or len(self._parts(pages)) <= 1:
            output_dir.mkdir()
            arguments = self._build_arguments(reader.pdf_path, output_dir)
            self._run([executable, *arguments], page_count)
            return reader.read(output_dir)
        ocr_mode = self._detect_ocr_mode(executable, reader.pdf_path)
        outputs = [
            reader.read(run.folder)
            for run in self._extract_pages(executable, reader.pdf_path, output_dir, pages, ocr_mode)
        ]
        found = [output for output in outputs if output is not None]
        if len(found) < len(outputs):
            return None
        warnings = tuple(text for output in found for text in output.warnings)
        markdown = join_page_ranges(output.markdown for output in found)
        return BackendOutput(markdown, reader.image_root, warnings)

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
    ) -> list[_Run]:
        runs = []
        for part in self._parts(pages):
            run = _Run(part, output_dir / f"part_{part[0]:05}")
            arguments = self._parse_arguments(
                pdf_path, run.folder, format_pages(part), ocr_mode, self._full_tier
            )
            self._run([executable, *arguments], len(part))
            runs.append(run)
        return runs

    def _candidates(self, pdf_path: Path, page_count: int) -> list[int]:
        """Return the pages that may not need the full tier, when they are worth reading apart."""
        choice = self._config.mineru_fast_plain_pages
        if choice == FastPlainPages.OFF or self._tier == LIGHT_TIER:
            return []
        try:
            candidates = plain_page_candidates(pdf_path)
        except (OSError, PdfiumError):
            return []
        if not _are_enough(candidates, page_count):
            return []
        return candidates if choice == FastPlainPages.ON or self._is_worth_it(page_count) else []

    def _is_worth_it(self, page_count: int) -> bool:
        """Tell whether the light tier helps: a GPU with enough memory gains little from it.

        When MinerU cannot tell whether it has a GPU, the configured tier reads every page.
        """
        if not fits_in_memory(page_count, _MEMORY, self._config):
            return True
        return self._has_gpu() is False

    def _extract_plain_pages(
        self, executable: str, reader: BundleReader, output_dir: Path, page_count: int
    ) -> _Run | None:
        """Read the plain pages with the light tier.

        It only saves time: when anything goes wrong, the configured tier reads every page.
        """
        pages = self._candidates(reader.pdf_path, page_count)
        for attempt in range(_MAX_LIGHT_RUNS):
            if not _are_enough(pages, page_count):
                break
            # A new folder each time: files of a refused run may be locked and stay on the disk
            run = _Run(pages, output_dir / f"plain_{attempt}")
            arguments = self._parse_arguments(
                reader.pdf_path, run.folder, format_pages(pages), self._ocr_mode, LIGHT_TIER
            )
            try:
                self._run([executable, *arguments])
                content = read_content(find_bundle(run.folder))
                if parse_mode(content) != "txt":
                    break
                found = plain_pages(read_blocks(content["pages"]), reader.pdf_path, reader.layers)
                kept = separable_pages(found, reader.shared_pages(run.folder))
            except Exception:
                break
            if _are_enough(kept, page_count):
                return _Run(kept, run.folder)
            # Too many plain pages share a paragraph with the others: read again without those
            pages = found
        return None

    def _require_supported_version(self, executable: str) -> None:
        version = installed_version(executable)
        if version is None or version >= MINIMUM_VERSION:
            return
        found, minimum = (".".join(map(str, item)) for item in (version, MINIMUM_VERSION))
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
            arguments = self._parse_arguments(pdf_path, Path(tmp_dir), "all", "auto", LIGHT_TIER)
            try:
                self._run([executable, *arguments])
                mode = parse_mode(read_content(find_bundle(Path(tmp_dir))))
            except Exception:  # Only an improvement: without it, MinerU decides for each part
                return "auto"
        return mode if mode in {"txt", "ocr"} else "auto"

    @property
    def _ocr_mode(self) -> str:
        return "auto" if self._config.enable_ocr else "txt"

    def _build_arguments(self, pdf_path: Path, output_dir: Path) -> list[str]:
        return self._parse_arguments(pdf_path, output_dir, "all", self._ocr_mode, self._full_tier)

    @staticmethod
    def _parse_arguments(
        pdf_path: Path, output_dir: Path, pages: str, ocr_mode: str, tier: str
    ) -> list[str]:
        arguments = ["parse", str(pdf_path), "--output", str(output_dir), "--pages", pages]
        arguments += ["--format", "zip", "--ocr-mode", ocr_mode]
        return [*arguments, "--tier", tier] if tier else arguments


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


def _are_enough(plain: Sequence[int], page_count: int) -> bool:
    return bool(plain) and len(plain) >= page_count * _MIN_PLAIN_SHARE
