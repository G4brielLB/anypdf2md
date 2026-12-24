"""Unit tests for the local-only Web UI state, multipart parser, and security guards."""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import patch

import pytest

from anypdf2md.domain.models import Document, Metadata, Page
from anypdf2md.llm import PrivacyViolationError
from anypdf2md.ui import create_ui_server
from anypdf2md.ui.jobs import JobManager, JobRequest
from anypdf2md.ui.multipart import parse_multipart
from anypdf2md.ui.status import collect_status


def test_ui_server_refuses_non_local_host() -> None:
    with pytest.raises(PrivacyViolationError):
        create_ui_server(host="0.0.0.0", port=0)


def test_multipart_parser_extracts_fields_and_pdf_files() -> None:
    boundary = "----AnyPdf2MdTestBoundary"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="reading_mode"\r\n\r\n'
        "true\r\n"
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="files"; filename="paper.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
        "%PDF-1.4 sample\r\n"
        f"--{boundary}--\r\n"
    ).encode()

    files, fields = parse_multipart(f"multipart/form-data; boundary={boundary}", body)
    assert fields["reading_mode"] == "true"
    assert len(files) == 1
    assert files[0][0] == "paper.pdf"
    assert files[0][1].startswith(b"%PDF-1.4")


def test_ui_state_status_job_execution_and_path_allowlist(
    sample_minimal_pdf: Path,
    tmp_path: Path,
) -> None:
    cfg_file = tmp_path / "ui_test.toml"
    cfg_file.write_text(
        f"""
[paths]
default_output_dir = '{tmp_path / "refs"}'
vault_path = '{tmp_path / "MyVault"}'
articles_subdir = "Leituras/Artigos"

[conversion]
backend = "docling"
""",
        encoding="utf-8",
    )

    state = JobManager(config_path=cfg_file)
    status = collect_status(state.load_config())
    assert status["default_output_dir"].endswith("refs")
    assert Path(status["reading_output_dir"]).parts[-3:] == ("MyVault", "Leituras", "Artigos")
    assert status["defaults"]["reading_mode"] is False

    fake_doc = Document(
        source_pdf=sample_minimal_pdf,
        backend_name="docling",
        markdown="# UI Test Paper\n\n## 1. Introduction\n\nConverted from local UI.",
        pages=[Page(page_number=1, markdown="Converted from local UI.")],
        metadata=Metadata(title="UI Test Paper", authors=["Alice Smith"], year=2025),
        elapsed_seconds=0.2,
    )

    with patch("anypdf2md.backends.docling.DoclingBackend.convert", return_value=fake_doc):
        job = state.create_job(
            uploaded_files=[("sample.pdf", sample_minimal_pdf.read_bytes())],
            request=JobRequest.from_form(
                {
                    "reading_mode": "false",
                    "output_dir": str(tmp_path / "refs"),
                    "backend": "docling",
                    "export_html": "true",
                    "review": "false",
                    "fetch_doi": "false",
                    "pdf_action": "copy",
                    "compress_pdf": "true",
                }
            ),
        )
        for _ in range(40):
            if job.status != "running":
                break
            time.sleep(0.05)

    assert job.status == "done"
    assert len(job.items) == 1
    item = job.items[0]
    assert item.citekey == "smith2025ui"
    note_path = Path(item.note_path)
    html_path = Path(item.html_path)
    assert note_path.is_file()
    assert html_path.is_file()
    assert "## Por que ler" not in note_path.read_text(encoding="utf-8")

    # Generated paths are allowed for /api/open; arbitrary paths are rejected
    assert state.is_allowed_path(item.note_path) is True
    assert state.is_allowed_path("/etc/passwd") is False
