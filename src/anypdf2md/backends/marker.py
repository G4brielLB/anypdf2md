"""Pluggable Marker backend (invokes the isolated `marker_single` CLI locally)."""

from __future__ import annotations

import re
from pathlib import Path

from anypdf2md.backends.cli_backend import BackendOutput, CliBackend
from anypdf2md.page_markers import page_marker

# Written by --paginate_output, with a zero-based page number
_PAGE_SEPARATOR_RE = re.compile(r"^\{(\d+)\}-{48}$", re.MULTILINE)


class MarkerBackend(CliBackend):
    """Delegates extraction to the local `marker_single` CLI."""

    label = "Marker"
    install_hint = "uv tool install --python 3.12 marker-pdf"

    @property
    def name(self) -> str:
        return "marker"

    @property
    def _executable(self) -> str:
        return self._config.marker_cmd.strip() or "marker_single"

    def _build_arguments(self, pdf_path: Path, output_dir: Path) -> list[str]:
        arguments = [str(pdf_path), "--output_dir", str(output_dir), "--output_format", "markdown"]
        arguments += ["--paginate_output"]
        arguments += ["--mode", self._config.marker_mode.strip() or "balanced"]
        if not self._config.extract_figures:
            arguments.append("--disable_image_extraction")
        if not self._config.enable_ocr:
            arguments.append("--disable_ocr")
        return arguments

    def _read_output(self, output_dir: Path, pdf_path: Path) -> BackendOutput | None:
        output = super()._read_output(output_dir, pdf_path)
        if output is None:
            return None
        markdown = _PAGE_SEPARATOR_RE.sub(
            lambda m: page_marker(int(m.group(1)) + 1), output.markdown
        )
        return output._replace(markdown=markdown)
