"""CLI tests using Typer CliRunner."""

from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from anypdf2md.cli.app import app
from anypdf2md.domain.models import Document, Metadata, Page

runner = CliRunner()


def test_cli_backends_lists_registered_backends() -> None:
    result = runner.invoke(app, ["backends"])
    assert result.exit_code == 0
    assert "docling" in result.stdout


def test_cli_config_show_outputs_valid_json() -> None:
    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0
    assert '"backend": "mineru"' in result.stdout


def test_cli_convert_creates_article_folder(
    sample_minimal_pdf: Path,
    tmp_path: Path,
) -> None:
    fake_doc = Document(
        source_pdf=sample_minimal_pdf,
        backend_name="docling",
        markdown="## Intro\n\nSample text.",
        pages=[Page(page_number=1, markdown="Sample text.")],
        metadata=Metadata(
            title="Edge Vision for Precision Livestock",
            authors=["Alice Smith"],
            year=2024,
        ),
    )
    with patch("anypdf2md.backends.docling.DoclingBackend.convert", return_value=fake_doc):
        result = runner.invoke(
            app,
            [
                "convert",
                str(sample_minimal_pdf),
                "--output",
                str(tmp_path),
                "--backend",
                "docling",
            ],
        )
    assert result.exit_code == 0
    assert (tmp_path / "smith2024edge" / "smith2024edge.md").is_file()
    assert (tmp_path / "smith2024edge" / "meta.json").is_file()
    assert (tmp_path / "smith2024edge" / "conversion-report.md").is_file()


def test_pypdf_warnings_do_not_reach_the_terminal() -> None:
    logger = logging.getLogger("pypdf")
    previous = logger.level
    try:
        logger.setLevel(logging.NOTSET)
        runner.invoke(app, ["--version"])
        assert not logger.isEnabledFor(logging.WARNING)
    finally:
        logger.setLevel(previous)
