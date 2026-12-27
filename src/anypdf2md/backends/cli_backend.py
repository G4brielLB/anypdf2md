"""Template for backends that run an external command and read the Markdown it writes."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import NamedTuple

from anypdf2md.backends.child_env import converter_env
from anypdf2md.backends.common import (
    build_summary_pages,
    collect_and_rewrite_figures,
    extract_basic_metadata,
    parse_sections_from_markdown,
    parse_tables_from_markdown,
)
from anypdf2md.backends.ligatures import with_right_ligatures
from anypdf2md.config.settings import ConversionConfig
from anypdf2md.domain.models import Document

_ERROR_LINE_RE = re.compile(r"^(?:[\w.]*(?:Error|Exception))\b.*?:", re.MULTILINE)
_ERROR_MAX_CHARS = 600


class BackendOutput(NamedTuple):
    """What an external converter wrote."""

    markdown: str
    image_root: Path
    warnings: tuple[str, ...] = ()


class CliBackend(ABC):
    """Runs a locally installed converter; subclasses only describe its command line."""

    label: str
    install_hint: str

    def __init__(self, config: ConversionConfig | None = None) -> None:
        self._config = config or ConversionConfig()

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique backend identifier."""

    @property
    @abstractmethod
    def _executable(self) -> str:
        """Command name or path of the converter."""

    @abstractmethod
    def _build_arguments(self, pdf_path: Path, output_dir: Path) -> list[str]:
        """Arguments that make the converter write its result inside `output_dir`."""

    def _extract(self, executable: str, pdf_path: Path, output_dir: Path) -> BackendOutput | None:
        """Run the converter and read its result; override it to use more than one execution."""
        self._run([executable, *self._build_arguments(pdf_path, output_dir)])
        return self._read_output(output_dir, pdf_path)

    def _read_output(self, output_dir: Path, pdf_path: Path) -> BackendOutput | None:
        """Return the Markdown and the folder its image links are relative to."""
        md_file = next(iter(sorted(output_dir.rglob("*.md"))), None)
        if md_file is None:
            return None
        return BackendOutput(md_file.read_text(encoding="utf-8"), md_file.parent)

    def is_available(self) -> bool:
        return self._resolve_executable() is not None

    def convert(self, pdf_path: Path) -> Document:
        executable = self._resolve_executable()
        if executable is None:
            raise RuntimeError(
                f"{self.label} CLI ({self._executable!r}) not found in PATH. "
                f"Install it in an isolated tool environment with: {self.install_hint}"
            )

        start = time.perf_counter()
        with (
            with_right_ligatures(pdf_path) as readable,
            tempfile.TemporaryDirectory(prefix=f"anypdf2md_{self.name}_") as tmp_dir,
        ):
            output = self._extract(executable, readable, Path(tmp_dir))
            if output is None:
                raise RuntimeError(f"{self.label} produced no Markdown output for {pdf_path.name}")
            raw_markdown, image_root, warnings = output
            markdown, figures = collect_and_rewrite_figures(
                raw_markdown,
                image_root,
                extract_figures=self._config.extract_figures,
            )

        sections = parse_sections_from_markdown(markdown)
        tables = parse_tables_from_markdown(markdown)
        metadata, page_count = extract_basic_metadata(pdf_path, markdown, sections)
        return Document(
            source_pdf=pdf_path,
            backend_name=self.name,
            markdown=markdown,
            pages=build_summary_pages(
                markdown,
                page_count,
                has_tables=bool(tables),
                has_figures=bool(figures),
            ),
            sections=sections,
            figures=figures,
            tables=tables,
            metadata=metadata,
            warnings=list(warnings),
            elapsed_seconds=time.perf_counter() - start,
        )

    def _run(self, command: list[str], page_count: int = 1) -> None:
        groups = -(-page_count // self._config.backend_timeout_pages)
        proc = subprocess.run(
            command,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=self._config.backend_timeout_seconds * groups,
            env=converter_env(),
            check=False,
        )
        if proc.returncode != 0:
            detail = _error_detail(proc.stderr or proc.stdout or "")
            raise RuntimeError(f"{self.label} failed (exit {proc.returncode}): {detail}")

    def _resolve_executable(self) -> str | None:
        resolved = shutil.which(self._executable)
        if resolved:
            return resolved
        expanded = Path(self._executable).expanduser()
        return str(expanded) if expanded.is_file() else None


def _error_detail(output: str) -> str:
    """Return the last error from its start, since a long one can hide its cause in the tail."""
    text = output.strip()
    errors = list(_ERROR_LINE_RE.finditer(text))
    if errors:
        return text[errors[-1].start() :][:_ERROR_MAX_CHARS].strip()
    return text[-_ERROR_MAX_CHARS:].strip()
