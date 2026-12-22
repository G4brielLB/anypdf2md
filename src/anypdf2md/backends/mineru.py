"""Pluggable MinerU backend (invokes isolated `mineru-kit parse` CLI locally)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from anypdf2md.backends.common import (
    build_summary_pages,
    collect_and_rewrite_figures,
    extract_basic_metadata,
    parse_sections_from_markdown,
    parse_tables_from_markdown,
)
from anypdf2md.config.settings import ConversionConfig
from anypdf2md.domain.models import Document


class MinerUBackend:
    """Academic PDF backend delegating extraction to the local `mineru-kit` CLI."""

    def __init__(self, config: ConversionConfig | None = None) -> None:
        self._config = config or ConversionConfig()

    @property
    def name(self) -> str:
        return "mineru"

    def is_available(self) -> bool:
        return self._resolve_executable() is not None

    def convert(self, pdf_path: Path) -> Document:
        exe = self._resolve_executable()
        if exe is None:
            raise RuntimeError(
                f"MinerU CLI ({self._config.mineru_cmd!r}) not found in PATH. "
                "Install it in an isolated tool environment with: "
                "uv tool install --python 3.12 mineru"
            )

        start = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="anypdf2md_mineru_") as tmp_dir:
            out_dir = Path(tmp_dir)
            cmd = [
                exe,
                "parse",
                str(pdf_path),
                "--output",
                str(out_dir),
                "--pages",
                "all",
                "--format",
                "markdown",
                "--ocr-mode",
                "auto" if self._config.enable_ocr else "txt",
            ]
            if self._config.mineru_tier.strip():
                cmd.extend(["--tier", self._config.mineru_tier.strip()])

            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self._config.backend_timeout_seconds,
                check=False,
            )
            if proc.returncode != 0:
                stderr_tail = (proc.stderr or proc.stdout or "").strip()[-400:]
                raise RuntimeError(f"MinerU failed (exit {proc.returncode}): {stderr_tail}")

            md_files = sorted(out_dir.rglob("*.md"))
            if not md_files:
                raise RuntimeError(f"MinerU produced no Markdown output for {pdf_path.name}")

            md_file = md_files[0]
            raw_markdown = md_file.read_text(encoding="utf-8")
            markdown, figures = collect_and_rewrite_figures(
                raw_markdown,
                md_file.parent,
                extract_figures=self._config.extract_figures,
            )

        sections = parse_sections_from_markdown(markdown)
        tables = parse_tables_from_markdown(markdown)
        metadata, page_count = extract_basic_metadata(pdf_path, markdown, sections)
        pages = build_summary_pages(
            markdown,
            page_count,
            has_tables=bool(tables),
            has_figures=bool(figures),
        )
        elapsed = time.perf_counter() - start
        return Document(
            source_pdf=pdf_path,
            backend_name=self.name,
            markdown=markdown,
            pages=pages,
            sections=sections,
            figures=figures,
            tables=tables,
            metadata=metadata,
            elapsed_seconds=elapsed,
        )

    def _resolve_executable(self) -> str | None:
        configured = self._config.mineru_cmd.strip() or "mineru-kit"
        resolved = shutil.which(configured)
        if resolved:
            return resolved
        expanded = Path(configured).expanduser()
        if expanded.is_file():
            return str(expanded)
        return None
