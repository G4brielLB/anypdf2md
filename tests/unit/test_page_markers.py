"""Tests for exact page markers: reading them from backends and writing them in the output."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from mcp_fakes import write_pdf

from anypdf2md.backends.docling_converter import _PAGE_BREAK, DoclingConverter
from anypdf2md.backends.marker import MarkerBackend
from anypdf2md.backends.mineru import MinerUBackend
from anypdf2md.backends.mineru_layout import locate_blocks, page_starts, read_blocks
from anypdf2md.config.settings import AppConfig
from anypdf2md.domain.models import Document, Figure, Section
from anypdf2md.page_markers import insert_page_markers, split_page_markers
from anypdf2md.postprocess import PageAlignmentPostProcessor, PageMarkerPostProcessor
from anypdf2md.services.factory import build_pipeline

MARKED = "<!-- page: 1 -->\n\n# Title\n\nIntro\n\n<!-- page: 3 -->\n\n## Results\n\nEnd"


def _block(content: str, **extra: Any) -> dict[str, Any]:
    return {"type": "text", "content": content, **extra}


def test_split_and_insert_are_inverse_operations() -> None:
    clean, pages, starts = split_page_markers(MARKED)
    assert clean == "# Title\n\nIntro\n\n## Results\n\nEnd"
    assert pages == {1: "# Title\n\nIntro", 3: "## Results\n\nEnd"}
    assert insert_page_markers(clean, starts) == MARKED
    assert split_page_markers("plain") == ("plain", {}, {})


def test_alignment_uses_markers_and_finalizer_restores_them() -> None:
    doc = Document(
        source_pdf=Path("missing.pdf"),
        backend_name="x",
        markdown=MARKED + "\n\n![](figures/a.png)",
        sections=[Section(title="Results", level=2, page_number=1)],
        figures=[Figure(figure_id="a", page_number=1, filename="a.png")],
    )
    doc = PageAlignmentPostProcessor().process(doc)
    assert "<!-- page" not in doc.markdown
    assert [page.page_number for page in doc.pages] == [1, 2, 3]
    assert doc.pages[1].markdown == ""
    assert doc.sections[0].page_number == doc.figures[0].page_number == 3
    assert PageMarkerPostProcessor().process(doc).markdown.startswith(MARKED)


def test_estimated_pages_never_become_markers() -> None:
    doc = Document(source_pdf=Path("missing.pdf"), backend_name="x", markdown="# A\n\nText")
    doc = PageMarkerPostProcessor().process(PageAlignmentPostProcessor().process(doc))
    assert doc.markdown == "# A\n\nText"


def test_mineru_page_starts_ignore_ambiguous_and_merged_blocks() -> None:
    markdown = (
        "# Title\n\nResults\n\nA paragraph that continues on the next page.\n\n"
        "Table 1: Scores\n\n<table></table>\n\nResults\n\n![](images/page_2_image_0.webp)\n\nEnd"
    )
    pages = [
        {"page_idx": 0, "blocks": [_block("Title"), _block("A paragraph that continues")]},
        {
            "page_idx": 1,
            "blocks": [
                _block("on the next page."),
                _block("<table></table>", captions=[_block("Table 1: Scores")]),
                _block("Results"),
            ],
        },
        {"page_idx": 2, "blocks": [_block("", image_source="images/page_2_image_0.webp")]},
    ]
    blocks = read_blocks(pages)
    locate_blocks(markdown, blocks)
    starts = page_starts(blocks)
    assert starts == {
        1: 0,
        2: markdown.index("Table 1"),
        3: markdown.index("![]("),
    }


@pytest.mark.parametrize("structured", ["valid", "corrupted", "absent"])
def test_mineru_reads_zip_bundle_with_or_without_page_data(
    sample_minimal_pdf: Path, structured: str
) -> None:
    pages = [{"page_idx": 0, "blocks": [_block("Title")]}]

    def _fake_run(cmd: list[str], **_kwargs: object) -> SimpleNamespace:
        output_dir = Path(cmd[cmd.index("--output") + 1])
        with zipfile.ZipFile(output_dir / "x.zip", "w") as bundle:
            bundle.writestr("markdown.md", "# Title\n\n![](images/a.webp)")
            bundle.writestr("images/a.webp", b"img")
            if structured != "absent":
                content = json.dumps({"pages": pages}) if structured == "valid" else "[]"
                bundle.writestr("structured_content.json", content)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    backend = MinerUBackend()
    with (
        patch.object(backend, "_resolve_executable", return_value="mineru-kit"),
        patch("anypdf2md.backends.cli_backend.subprocess.run", side_effect=_fake_run),
    ):
        doc = backend.convert(sample_minimal_pdf)
    assert doc.figures[0].image_bytes == b"img"
    assert doc.markdown.startswith("<!-- page: 1 -->") is (structured == "valid")


def test_marker_page_separators_become_markers(tmp_path: Path) -> None:
    separator = "-" * 48
    text = f"\n\n{{0}}{separator}\n\n# T\n\n{{1}}{separator}\n\nB"
    (tmp_path / "x.md").write_text(text, encoding="utf-8")
    output = MarkerBackend()._read_output(tmp_path, tmp_path / "x.pdf")
    assert output is not None
    assert split_page_markers(output[0])[1] == {1: "# T", 2: "B"}


def test_docling_breaks_are_numbered_even_with_blank_pages() -> None:
    def _item(page: int) -> tuple[SimpleNamespace, int]:
        return SimpleNamespace(prov=[SimpleNamespace(page_no=page)]), 0

    dl_doc = SimpleNamespace(iterate_items=lambda: [_item(1), _item(1), _item(3)])
    markdown = f"# T\n\n{_PAGE_BREAK}\n\nB"
    numbered = DoclingConverter._number_page_breaks(dl_doc, markdown)
    assert split_page_markers(numbered)[1] == {1: "# T", 3: "B"}
    # An inconsistent count must not produce wrong page numbers
    unsure = DoclingConverter._number_page_breaks(dl_doc, f"{markdown}\n\n{_PAGE_BREAK}\n\nC")
    assert unsure == "# T\n\nB\n\nC"


@pytest.mark.parametrize("enabled", [True, False])
def test_page_markers_reach_the_note_but_stay_invisible_in_html(
    tmp_path: Path, enabled: bool
) -> None:
    sample_minimal_pdf = write_pdf(tmp_path / "three.pdf", 3)
    config = AppConfig()
    config.conversion.backend = "docling"
    config.conversion.page_markers = enabled
    config.metadata.fetch_doi = False
    doc = Document(source_pdf=sample_minimal_pdf, backend_name="docling", markdown=MARKED)
    with patch("anypdf2md.backends.docling.DoclingBackend.convert", return_value=doc):
        result = build_pipeline(config).run(
            sample_minimal_pdf, output_root=tmp_path, export_html=True
        )
    assert ("<!-- page: 3 -->\n\n## Results" in result.note_path.read_text("utf-8")) is enabled
    assert result.html_path is not None
    assert "page: 3" not in result.html_path.read_text("utf-8")
