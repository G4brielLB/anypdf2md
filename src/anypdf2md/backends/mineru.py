"""Pluggable MinerU backend (invokes the isolated `mineru-kit parse` CLI locally)."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from pypdfium2 import PdfiumError

from anypdf2md.backends.child_env import converter_env
from anypdf2md.backends.cli_backend import BackendOutput, CliBackend
from anypdf2md.backends.common import count_pages
from anypdf2md.backends.memory_plan import MemoryProfile, memory_notices, plan_page_ranges
from anypdf2md.backends.mineru_layout import locate_blocks, read_blocks
from anypdf2md.backends.recovery import MissingContentRecovery
from anypdf2md.config.settings import DocumentType
from anypdf2md.page_markers import join_page_ranges

_CONTENT_FILE = "structured_content.json"
# Measured with MinerU 4.4.6 on Apple Silicon: peaks of 3.5 to 4.6 GB for 7 to 9 pages,
# 5.3 GB for 18, and 6.4 GB for 36.
# The "flash" tier uses no models and stays under 0.5 GB.
_MEMORY = MemoryProfile(base_gb=3.8, per_page_gb=0.1)
_LIGHT_TIER = "flash"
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
        if self._config.mineru_tier.strip() == _LIGHT_TIER:
            return []
        return memory_notices(self._page_ranges(pdf_path), _MEMORY, self.label)

    def _page_ranges(self, pdf_path: Path) -> list[tuple[int, int]]:
        page_count = count_pages(pdf_path)
        if self._config.mineru_tier.strip() == _LIGHT_TIER:
            return [(1, page_count)]
        return plan_page_ranges(page_count, _MEMORY, self._config)

    def _extract(self, executable: str, pdf_path: Path, output_dir: Path) -> None:
        self._require_supported_version(executable)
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
                archive = next(Path(tmp_dir).rglob("*.zip"))
                with zipfile.ZipFile(archive) as bundle:
                    content: Any = json.loads(bundle.read(_CONTENT_FILE))
                mode = _parse_mode(content)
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

    def _read_output(self, output_dir: Path, pdf_path: Path) -> BackendOutput | None:
        """Read one zip bundle per part; image names carry the page, so they never collide."""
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
        return BackendOutput(join_page_ranges(parts), merged_dir, tuple(warnings))

    def _read_bundle(self, folder: Path, pdf_path: Path) -> BackendOutput | None:
        """Add page markers and recovered content, since the bundle tells where every block is."""
        output = super()._read_output(folder, pdf_path)
        if output is None:
            return None
        try:
            content: Any = json.loads((folder / _CONTENT_FILE).read_text(encoding="utf-8"))
            blocks = read_blocks(content["pages"])
            locate_blocks(output.markdown, blocks)
            recovery = MissingContentRecovery(output.markdown, blocks, folder)
            markdown = recovery.run(
                pdf_path,
                [int(page["page_idx"]) + 1 for page in content["pages"]],
                trust_text_layer=_parse_mode(content) == "txt",
                running_text=self._config.document_type == DocumentType.GENERAL,
            )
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
