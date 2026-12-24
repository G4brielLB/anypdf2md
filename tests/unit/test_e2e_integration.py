"""End-to-end integration test exercising every stage of the anypdf2md pipeline together."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from anypdf2md.config.settings import AppConfig, LlmConfig, MetadataConfig
from anypdf2md.domain.models import Document, Figure, Metadata, Table
from anypdf2md.llm import OpenAICompatibleClient, PdfPageImageRenderer, SelectiveVisionLlmReviewer
from anypdf2md.metadata import CrossRefDoiMetadataExtractor, LocalAcademicMetadataExtractor
from anypdf2md.postprocess import (
    AcademicNoisePostProcessor,
    AcademicStructurePostProcessor,
    FigureAndTablePostProcessor,
    PageAlignmentPostProcessor,
)
from anypdf2md.quality import (
    FigureCaptionChecker,
    FrontmatterQualityChecker,
    ReadingOrderChecker,
    ReferencesChecker,
    TableQualityChecker,
)
from anypdf2md.services import (
    BetterBibTexCitekeyGenerator,
    ConversionPipeline,
    FilesystemArticleWriter,
    JinjaHtmlRenderer,
    JinjaNoteRenderer,
    PypdfCompressor,
)


def test_full_pipeline_end_to_end_with_review_html_and_rerun_preservation(
    sample_minimal_pdf: Path,
    tmp_path: Path,
) -> None:
    raw_markdown = (
        "This CVPR paper is the Open Access version, provided by the "
        "Computer Vision Foundation.\n\n"
        "# Edge Vision for Precision Livestock\n\n"
        "Alice Smith1, Bob Jones2\n\n"
        "**Abstract**\n\n"
        "We present an edge vision framework for continuous livestock monitoring.\n\n"
        "Keywords: edge ai; precision livestock; computer vision.\n\n"
        "## 1. Introduction\n\n"
        "Inline formula \\(w_i x_i\\) and display equation:\n\n"
        "\\[y = \\sum_{i=1}^{n} w_i x_i\\]\n\n"
        "## 2. Dataset\n\n"
        "## 2.1. Collection\n\n"
        "![](figures/fig_001.png)\n\n"
        "Figure 1. Edge camera deployment in the barn.\n\n"
        '<table><tr><th rowspan="2">Model</th><th colspan="2">Metrics</th></tr>'
        "<tr><th>mAP</th><th>FPS</th></tr>"
        "<tr><td>Ours</td><td>95.2</td><td>42</td></tr></table>\n\n"
        "There is a small OCR typo: Statisties.\n\n"
        "## References\n\n"
        "[1] A. Author, 2022.\n\n"
        "[2] B. Author, 2023.\n\n"
        "[3] C. Author, 2024.\n"
    )

    class _StubBackend:
        name = "mineru"

        def is_available(self) -> bool:
            return True

        def convert(self, pdf_path: Path) -> Document:
            return Document(
                source_pdf=pdf_path,
                backend_name=self.name,
                markdown=raw_markdown,
                figures=[
                    Figure(
                        figure_id="fig_001",
                        page_number=1,
                        filename="fig_001.png",
                        image_bytes=b"\x89PNG\r\n\x1a\nfake",
                    )
                ],
                tables=[
                    Table(
                        table_id="table_1",
                        page_number=1,
                        html=(
                            '<table><tr><th rowspan="2">Model</th><th colspan="2">Metrics</th></tr>'
                            "<tr><th>mAP</th><th>FPS</th></tr>"
                            "<tr><td>Ours</td><td>95.2</td><td>42</td></tr></table>"
                        ),
                        has_merged_cells=True,
                    )
                ],
                metadata=Metadata(year=2024, doi="10.1234/edge.2024.001"),
                elapsed_seconds=1.5,
            )

    class _StubLlmClient(OpenAICompatibleClient):
        def __init__(self) -> None:
            super().__init__(
                LlmConfig(base_url="http://localhost:1234/v1", model="qwen/qwen3.5-9b")
            )

        def resolve_model(self) -> str:
            return "qwen/qwen3.5-9b"

        def chat_vision(
            self,
            *,
            system_prompt: str,
            user_text: str,
            image_png_bytes: bytes | None = None,
        ) -> str:
            if "bibliographic metadata" in system_prompt.lower():
                return json.dumps(
                    {
                        "journal": "CVPR",
                        "tags": ["edge-ai", "precision-livestock"],
                    }
                )
            return json.dumps(
                {
                    "edits": [
                        {
                            "find": "Statisties",
                            "replace": "Statistics",
                            "reason": "Fix OCR typo",
                        }
                    ]
                }
            )

    cfg = AppConfig(metadata=MetadataConfig(fetch_doi=False))
    output_root = tmp_path / "Leituras" / "Artigos"

    pipeline = ConversionPipeline(
        backend=_StubBackend(),
        citekey_generator=BetterBibTexCitekeyGenerator(cfg.citekey),
        note_renderer=JinjaNoteRenderer(cfg.note, cfg.paths, cfg.conversion.pdf_action),
        article_writer=FilesystemArticleWriter(cfg, pdf_compressor=PypdfCompressor()),
        post_processors=(
            AcademicNoisePostProcessor(),
            AcademicStructurePostProcessor(),
            FigureAndTablePostProcessor(),
            PageAlignmentPostProcessor(),
        ),
        metadata_extractors=(
            LocalAcademicMetadataExtractor(),
            CrossRefDoiMetadataExtractor(cfg.metadata),
        ),
        quality_checkers=(
            ReadingOrderChecker(),
            TableQualityChecker(),
            FigureCaptionChecker(),
            ReferencesChecker(),
            FrontmatterQualityChecker(),
        ),
        llm_reviewer=SelectiveVisionLlmReviewer(
            cfg.llm,
            client=_StubLlmClient(),
            page_renderer=PdfPageImageRenderer(max_dim=512),
        ),
        html_renderer=JinjaHtmlRenderer(cfg.paths),
        default_output_root=output_root,
    )

    result = pipeline.run(sample_minimal_pdf, review=True, export_html=True)
    assert result.citekey == "smith2024edge"
    assert result.reviewed_by_llm is True
    assert result.html_path is not None and result.html_path.is_file()
    assert (result.output_dir / "figures" / "fig_001.png").is_file()

    note_text = result.note_path.read_text(encoding="utf-8")
    fm = yaml.safe_load(note_text.split("---", maxsplit=2)[1])
    assert fm["journal"] == "CVPR"
    assert "edge-ai" in fm["tags"]
    assert fm["reviewed_by_llm"] is True
    assert "Open Access version" not in note_text
    assert "### 2.1. Collection" in note_text
    assert "![Figure 1. Edge camera deployment in the barn.](figures/fig_001.png)" in note_text
    assert "Statistics" in note_text
    assert "Statisties" not in note_text

    html_text = result.html_path.read_text(encoding="utf-8")
    assert '<th colspan="2">Metrics</th>' in html_text
    assert "$w_i x_i$" in html_text

    report_text = result.report_path.read_text(encoding="utf-8")
    assert "Fix OCR typo" in report_text
    assert result.issues == []

    # Simulate manual Obsidian user edits + Zotero sync + task item, then re-run conversion
    edited_note = (
        note_text.replace("## Por que ler\n\n", "## Por que ler\nReferência central da tese.\n\n")
        .replace(
            "<!-- Reservado para sincronização futura com Zotero "
            "(Seção/Subseção: Trecho -> Anotação) -->",
            "- **1. Introduction**: > edge vision framework -> Ideia principal",
        )
        .replace("- [ ] \n", "- [ ] Replicar experimento no dataset local\n")
    )
    result.note_path.write_text(edited_note, encoding="utf-8")

    rerun = pipeline.run(sample_minimal_pdf, review=False, export_html=False)
    rerun_note = rerun.note_path.read_text(encoding="utf-8")
    assert "Referência central da tese." in rerun_note
    assert "Ideia principal" in rerun_note
    assert "Replicar experimento no dataset local" in rerun_note
