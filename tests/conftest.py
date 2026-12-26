"""Shared pytest fixtures using minimal synthetic PDFs built with pypdf."""

from __future__ import annotations

from pathlib import Path

import pytest
from pypdf import PdfWriter


@pytest.fixture
def sample_minimal_pdf(tmp_path: Path) -> Path:
    """Create a valid minimal local PDF with embedded bibliographic metadata."""
    pdf_path = tmp_path / "Smith - 2024 - Edge Vision.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.add_metadata(
        {
            "/Title": "Edge Vision for Precision Livestock",
            "/Author": "Alice Smith; Bob Jones",
            "/Keywords": "edge ai, computer vision, livestock",
            "/CreationDate": "D:20240501120000Z",
        }
    )
    with pdf_path.open("wb") as fh:
        writer.write(fh)
    return pdf_path


@pytest.fixture(autouse=True)
def _docling_reported_as_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Docling is an optional extra; tests stub its conversion and must run without it."""
    monkeypatch.setattr(
        "anypdf2md.backends.docling.DoclingBackend.is_available", lambda _self: True
    )


@pytest.fixture(autouse=True)
def _supported_mineru_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests replace the MinerU command, so its version is never asked for real."""
    monkeypatch.setattr(
        "anypdf2md.backends.mineru.installed_version", lambda _executable: (4, 5, 2)
    )


@pytest.fixture(autouse=True)
def _computer_with_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tests must not depend on the graphics card of the computer that runs them."""
    monkeypatch.setattr("anypdf2md.backends.mineru.has_usable_gpu", lambda _executable: True)


@pytest.fixture
def needs_symlinks(tmp_path: Path) -> None:
    """Windows only creates links with administrator rights or in developer mode."""
    probe = tmp_path / "symlink-probe"
    try:
        probe.symlink_to(tmp_path / "missing")
    except OSError:
        pytest.skip("this account cannot create symbolic links")
    probe.unlink()
