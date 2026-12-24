"""Pluggable MinerU backend (invokes the isolated `mineru-kit parse` CLI locally)."""

from __future__ import annotations

from pathlib import Path

from anypdf2md.backends.cli_backend import CliBackend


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
        arguments += ["--format", "markdown"]
        arguments += ["--ocr-mode", "auto" if self._config.enable_ocr else "txt"]
        if self._config.mineru_tier.strip():
            arguments += ["--tier", self._config.mineru_tier.strip()]
        return arguments
