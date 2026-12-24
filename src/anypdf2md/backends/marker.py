"""Pluggable Marker backend (invokes the isolated `marker_single` CLI locally)."""

from __future__ import annotations

from pathlib import Path

from anypdf2md.backends.cli_backend import CliBackend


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
        arguments += ["--mode", self._config.marker_mode.strip() or "balanced"]
        if not self._config.extract_figures:
            arguments.append("--disable_image_extraction")
        if not self._config.enable_ocr:
            arguments.append("--disable_ocr")
        return arguments
