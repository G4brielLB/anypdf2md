"""Tests for batch conversion, JSON output, and the general document type."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from typer.testing import CliRunner, Result

from anypdf2md.cli.app import app
from anypdf2md.domain.models import Document, Metadata
from anypdf2md.services.batch import collect_pdfs
from anypdf2md.services.filename_key import FilenameKeyGenerator


def _convert(_self: object, pdf_path: Path) -> Document:
    print("noise from the backend")
    if "broken" in pdf_path.name:
        raise RuntimeError("cannot read [this] file")
    return Document(
        source_pdf=pdf_path,
        backend_name="docling",
        markdown="# Monthly Report\n\nCites doi 10.1234/another.work here.\n\nText.",
        metadata=Metadata(title="Monthly Report", doi="10.1234/another.work"),
    )


@pytest.fixture(autouse=True)
def _fake_backend() -> Iterator[None]:
    with patch("anypdf2md.backends.docling.DoclingBackend.convert", new=_convert):
        yield


def _pdf(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.4 " + str(path).encode())
    return path


def _run(*args: str | Path) -> Result:
    common = ["convert", "--backend", "docling", "--no-fetch-doi"]
    return CliRunner().invoke(app, [*common, *map(str, args)])


def _json(result: Result) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(result.stdout)
    return data


def test_folder_search_skips_hidden_files_duplicates_and_previous_output(tmp_path: Path) -> None:
    first = _pdf(tmp_path / "a.pdf")
    second = _pdf(tmp_path / "B.PDF")
    nested = _pdf(tmp_path / "sub" / "c.pdf")
    _pdf(tmp_path / "._a.pdf")
    done = _pdf(tmp_path / "output" / "key" / "key.pdf").parent
    (done / "meta.json").write_text("{}")
    (done / "conversion-report.md").write_text("")

    assert set(collect_pdfs([tmp_path, first])) == {first.resolve(), second.resolve()}
    assert nested.resolve() in collect_pdfs([tmp_path], recursive=True)
    assert len(collect_pdfs([tmp_path], recursive=True)) == 3


def test_batch_json_is_clean_and_one_failure_does_not_stop_the_rest(tmp_path: Path) -> None:
    source = tmp_path / "in"
    for name in ("a.pdf", "broken.pdf", "z.pdf"):
        _pdf(source / name)
    result = _run(source, "--output", tmp_path / "out", "--type", "general", "--json")
    data = _json(result)
    assert result.exit_code == 1
    assert data["status"] == "completed_with_errors"
    assert [item["status"] for item in data["results"]] == ["done", "error", "done"]
    assert data["results"][1]["error_message"] == "cannot read [this] file"
    assert Path(data["results"][0]["note_path"]).is_file()
    assert "noise from the backend" in result.stderr


@pytest.mark.parametrize("args", [["empty"], ["missing.pdf"], ["empty", "--config", "no.toml"]])
def test_json_is_valid_when_nothing_is_converted(tmp_path: Path, args: list[str]) -> None:
    (tmp_path / "empty").mkdir()
    result = _run(tmp_path / args[0], *args[1:], "--json", "--output", tmp_path / "out")
    data = _json(result)
    assert result.exit_code == 1
    assert data["status"] == "error"
    assert data["error_message"] or data["results"][0]["error_message"]


def test_citekey_override_is_refused_for_several_pdfs(tmp_path: Path) -> None:
    result = _run(_pdf(tmp_path / "a.pdf"), _pdf(tmp_path / "b.pdf"), "--citekey", "k")
    assert result.exit_code == 1
    assert "single PDF" in result.stdout


def test_general_documents_use_file_names_and_skip_paper_rules(tmp_path: Path) -> None:
    out = tmp_path / "out"
    first = _pdf(tmp_path / "jan" / "Relatório Técnico (v2).pdf")
    # Same file name and title, but another document: it must not replace the first one
    second = _pdf(tmp_path / "feb" / "Relatório Técnico (v2).pdf")
    data = _json(_run(first, second, first, "--output", out, "--type", "general", "--json"))
    keys = [item["citekey"] for item in data["results"]]
    assert keys == ["relatorio-tecnico-v2", "relatorio-tecnico-v2-a"]
    again = _json(_run(second, "--output", out, "--type", "general", "--json"))
    assert again["results"][0]["citekey"] == "relatorio-tecnico-v2-a"

    note = Path(data["results"][0]["note_path"]).read_text("utf-8")
    assert "type: document" in note
    assert "doi: null" in note
    report = Path(data["results"][0]["report_path"]).read_text("utf-8")
    for code in ("MISSING_AUTHORS", "MISSING_YEAR", "MISSING_REFERENCES_SECTION"):
        assert code not in report


def test_filename_key_never_escapes_or_ends_up_empty() -> None:
    generator = FilenameKeyGenerator()
    assert generator.generate(Metadata(), Path("../../..weird..name.pdf")) == "weird-name"
    assert generator.generate(Metadata(title="Título"), Path("報告.pdf")) == "titulo"
    assert generator.generate(Metadata(), Path("報告.pdf")) == "document"
    assert len(generator.generate(Metadata(), Path("a" * 300 + ".pdf"))) == 80
