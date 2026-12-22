"""Unit tests for DoclingBackend helpers, BackendRegistry, and PypdfCompressor."""

from __future__ import annotations

from pathlib import Path

import pytest

from anypdf2md.backends.docling import DoclingBackend
from anypdf2md.backends.registry import BackendNotAvailableError, BackendRegistry
from anypdf2md.config.settings import ConversionConfig
from anypdf2md.domain.models import Document, Figure, Table
from anypdf2md.services.pdf_compressor import PypdfCompressor


def test_docling_figure_linking_replaces_placeholders_and_drops_empty_slots() -> None:
    raw = "Intro\n\n<!-- image -->\n\nMiddle\n\n<!-- image -->\n\nEnd"
    fig = Figure(
        figure_id="p1_fig1",
        page_number=1,
        filename="fig_p01_01.png",
        caption="Figure 1. Architecture",
    )
    linked = DoclingBackend._link_figures_in_markdown(raw, [None, fig])
    assert "<!-- image -->" not in linked
    assert "![Figure 1. Architecture](figures/fig_p01_01.png)" in linked


def test_docling_replaces_only_complex_tables_with_html() -> None:
    simple_md = "| A | B |\n|---|---|\n| 1 | 2 |"
    complex_md = "| H1 | H1 |\n|---|---|\n| x | y |"
    complex_html = '<table><tr><th colspan="2">H1</th></tr><tr><td>x</td><td>y</td></tr></table>'
    body = f"Before\n\n{simple_md}\n\nMiddle\n\n{complex_md}\n\nAfter"

    tables = [
        Table(table_id="t1", page_number=1, markdown=simple_md, html="<table></table>"),
        Table(
            table_id="t2",
            page_number=1,
            markdown=complex_md,
            html=complex_html,
            has_merged_cells=True,
        ),
    ]
    updated = DoclingBackend._replace_complex_tables_with_html(body, tables)
    assert simple_md in updated
    assert complex_html in updated
    assert complex_md not in updated


def test_docling_extract_metadata_reads_pypdf_fields(sample_minimal_pdf: Path) -> None:
    meta = DoclingBackend._extract_metadata(
        sample_minimal_pdf,
        markdown="# Heading\n\nDOI: 10.1234/edge.2024.001",
        sections=[],
    )
    assert meta.title == "Edge Vision for Precision Livestock"
    assert meta.year == 2024
    assert meta.doi == "10.1234/edge.2024.001"
    assert "Alice Smith" in meta.authors


def test_pypdf_compressor_writes_valid_destination(
    sample_minimal_pdf: Path,
    tmp_path: Path,
) -> None:
    dest = tmp_path / "out" / "compressed.pdf"
    orig_bytes, final_bytes = PypdfCompressor().compress(sample_minimal_pdf, dest)
    assert dest.is_file()
    assert orig_bytes > 0
    assert 0 < final_bytes <= orig_bytes


def test_registry_falls_back_when_preferred_unavailable() -> None:
    class UnavailableBackend:
        name = "unavailable"

        def is_available(self) -> bool:
            return False

        def convert(self, pdf_path: Path) -> Document:  # pragma: no cover
            raise NotImplementedError

    registry = BackendRegistry()
    registry.register("unavailable", lambda _cfg: UnavailableBackend())
    registry.register("docling", lambda cfg: DoclingBackend(cfg))

    resolved = registry.resolve("unavailable", ConversionConfig(), fallback_names=["docling"])
    assert resolved.name == "docling"


def test_registry_raises_when_no_backend_available() -> None:
    registry = BackendRegistry()
    with pytest.raises(BackendNotAvailableError):
        registry.resolve("missing", ConversionConfig())
