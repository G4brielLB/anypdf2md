"""Unit tests for DoclingBackend helpers, BackendRegistry, and PypdfCompressor."""

from __future__ import annotations

import base64
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pypdf import PdfWriter
from typer.testing import CliRunner

from anypdf2md.backends.common import collect_and_rewrite_figures, extract_basic_metadata
from anypdf2md.backends.docling import DoclingBackend
from anypdf2md.backends.docling_converter import DoclingConverter
from anypdf2md.backends.marker import MarkerBackend
from anypdf2md.backends.mineru import MinerUBackend, installed_version
from anypdf2md.backends.registry import BackendNotAvailableError, BackendRegistry
from anypdf2md.cli.app import app
from anypdf2md.config.settings import AppConfig, ConversionConfig
from anypdf2md.domain.models import Document, Figure, Table
from anypdf2md.services.options import ConversionOptions
from anypdf2md.services.pdf_compressor import PypdfCompressor


def test_docling_figure_linking_replaces_placeholders_and_drops_empty_slots() -> None:
    raw = "Intro\n\n<!-- image -->\n\nMiddle\n\n<!-- image -->\n\nEnd"
    fig = Figure(
        figure_id="p1_fig1",
        page_number=1,
        filename="fig_p01_01.png",
        caption="Figure 1. Architecture",
    )
    linked = DoclingConverter._link_figures_in_markdown(raw, [None, fig])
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
    updated = DoclingConverter._replace_complex_tables_with_html(body, tables)
    assert simple_md in updated
    assert complex_html in updated
    assert complex_md not in updated


def test_basic_metadata_reads_pypdf_fields(sample_minimal_pdf: Path) -> None:
    meta, page_count = extract_basic_metadata(
        sample_minimal_pdf,
        markdown="# Heading\n\nDOI: 10.1234/edge.2024.001",
        sections=[],
    )
    assert page_count == 1
    assert meta.title == "Edge Vision for Precision Livestock"
    assert (meta.year, meta.year_is_guess) == (2024, True)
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


def test_collect_and_rewrite_figures_decodes_base64_images(tmp_path: Path) -> None:
    payload = base64.b64encode(b"fake-png-bytes").decode("ascii")
    md = f"Intro\n\n![Architecture](data:image/png;base64,{payload})\n\nEnd"
    rewritten, figures = collect_and_rewrite_figures(md, tmp_path, extract_figures=True)

    assert len(figures) == 1
    assert figures[0].filename == "fig_001.png"
    assert figures[0].image_bytes == b"fake-png-bytes"
    assert figures[0].caption == "Architecture"
    assert "![Architecture](figures/fig_001.png)" in rewritten
    assert "data:image" not in rewritten


def test_mineru_and_marker_report_unavailable_when_binary_missing() -> None:
    cfg = ConversionConfig(mineru_cmd="nonexistent_mineru_bin", marker_cmd="nonexistent_marker_bin")
    assert MinerUBackend(cfg).is_available() is False
    assert MarkerBackend(cfg).is_available() is False


def test_mineru_backend_parses_subprocess_output(
    sample_minimal_pdf: Path,
    tmp_path: Path,
) -> None:
    def _fake_run(cmd: list[str], **_kwargs: object) -> object:
        out_idx = cmd.index("--output") + 1
        out_dir = Path(cmd[out_idx])
        img_b64 = base64.b64encode(b"jpegdata").decode("ascii")
        content = (
            "# Paper Title\n\n## 1. Intro\n\n$$E = mc^2$$\n\n"
            f"![](data:image/jpeg;base64,{img_b64})\n"
        )
        with zipfile.ZipFile(out_dir / "result.zip", "w") as bundle:
            bundle.writestr("markdown.md", content)

        class _Proc:
            returncode = 0
            stdout = ""
            stderr = ""

        return _Proc()

    backend = MinerUBackend(ConversionConfig())
    with (
        patch.object(backend, "_resolve_executable", return_value="/usr/local/bin/mineru-kit"),
        patch("anypdf2md.backends.cli_backend.subprocess.run", side_effect=_fake_run),
    ):
        doc = backend.convert(sample_minimal_pdf)

    assert doc.backend_name == "mineru"
    assert len(doc.figures) == 1
    assert doc.figures[0].filename == "fig_001.jpg"
    assert "$$E = mc^2$$" in doc.markdown
    assert len(doc.sections) == 2


@pytest.mark.parametrize(
    ("output", "version"),
    [("MinerU version: 4.5.2\nPython version: 3.12.16", (4, 5, 2)), ("unexpected", None)],
)
def test_mineru_version_is_read(output: str, version: tuple[int, int, int] | None) -> None:
    proc = SimpleNamespace(returncode=0, stdout=output, stderr="")
    with patch("anypdf2md.backends.mineru.subprocess.run", return_value=proc):
        assert installed_version("mineru-kit") == version


def test_unreadable_mineru_version_does_not_raise() -> None:
    assert installed_version("nonexistent_mineru_bin") is None


@pytest.mark.parametrize("version", [(4, 5, 2), (4, 10, 0), None])
def test_supported_or_unknown_mineru_version_is_accepted(
    version: tuple[int, int, int] | None,
) -> None:
    with patch("anypdf2md.backends.mineru.installed_version", return_value=version):
        MinerUBackend()._require_supported_version("mineru-kit")


def test_old_mineru_is_refused_with_the_commands_to_update(sample_minimal_pdf: Path) -> None:
    backend = MinerUBackend()
    with (
        patch.object(backend, "_resolve_executable", return_value="mineru-kit"),
        patch("anypdf2md.backends.mineru.installed_version", return_value=(4, 4, 6)),
        pytest.raises(RuntimeError, match=r"4\.4\.6 is too old.*mineru>=4\.5\.2.*models download"),
    ):
        backend.convert(sample_minimal_pdf)


def test_failure_message_shows_the_start_of_a_long_error() -> None:
    error = "Error: Failed to parse a.pdf: the cause. "
    script = f"import sys; sys.exit('progress 100%\\n{error}' + 'x' * 900)"
    with pytest.raises(RuntimeError, match=r"\(exit 1\): Error: Failed to parse"):
        MarkerBackend()._run([sys.executable, "-c", script])


def test_explicit_backend_never_falls_back() -> None:
    chosen = ConversionOptions(backend="marker").apply_to(AppConfig())
    assert chosen.conversion.fallback_backends == []
    assert ConversionOptions().apply_to(AppConfig()).conversion.fallback_backends == ["docling"]


def test_missing_config_is_a_short_error() -> None:
    result = CliRunner().invoke(app, ["backends", "--config", "missing.toml"])
    assert result.exit_code == 1
    assert "Config file not found" in result.output


def test_xml_record_in_the_pdf_keywords_is_ignored(tmp_path: Path) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.add_metadata({"/Keywords": "<Bill><Kind>PL, Law</Kind></Bill>"})
    path = tmp_path / "bill.pdf"
    writer.write(path)
    assert extract_basic_metadata(path, "Body", [])[0].keywords == []


def test_page_printed_from_a_browser_has_no_title_or_author(tmp_path: Path) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.add_metadata({"/Title": "https:/site.org/articles/1/pdf", "/Author": "Jane Roe"})
    path = tmp_path / "paper.pdf"
    writer.write(path)
    metadata = extract_basic_metadata(path, "Body", [])[0]
    assert (metadata.title, metadata.authors) == ("paper", [])
