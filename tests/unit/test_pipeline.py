"""Unit tests for JinjaNoteRenderer, FilesystemArticleWriter, and ConversionPipeline."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from anypdf2md.config.settings import AppConfig, NoteConfig, NoteMode, PathsConfig, PdfAction
from anypdf2md.domain.models import Document, Metadata, Page, Section
from anypdf2md.services.citekey import BetterBibTexCitekeyGenerator
from anypdf2md.services.pdf_compressor import PypdfCompressor
from anypdf2md.services.pipeline import ConversionPipeline
from anypdf2md.services.renderer import JinjaNoteRenderer
from anypdf2md.services.writer import FilesystemArticleWriter


class _FakeBackend:
    """Deterministic PdfBackend double for fast unit tests (DIP)."""

    name = "docling"

    def is_available(self) -> bool:
        return True

    def convert(self, pdf_path: Path) -> Document:
        return Document(
            source_pdf=pdf_path,
            backend_name=self.name,
            markdown="## 1. Introduction\n\nEdge AI improves livestock monitoring.",
            pages=[Page(page_number=1, markdown="Edge AI improves livestock monitoring.")],
            sections=[Section(title="1. Introduction", level=2, page_number=1)],
            metadata=Metadata(
                title="Edge Vision for Precision Livestock",
                authors=["Alice Smith", "Bob Jones"],
                year=2024,
                doi="10.1234/edge.2024.001",
            ),
            elapsed_seconds=0.12,
        )


def test_renderer_generates_valid_dataview_frontmatter_and_preserves_user_notes() -> None:
    renderer = JinjaNoteRenderer(NoteConfig(), PathsConfig(), PdfAction.COPY)
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="docling",
        markdown="## Introduction\n\nBody text.",
        metadata=Metadata(
            title="Test Academic Paper",
            authors=["Silva, Maria"],
            year=2024,
            doi="10.1000/test",
            abstract="Short abstract.",
        ),
    )

    first_note = renderer.render(doc, "silva2024test")
    assert first_note.startswith("---\n")
    frontmatter_raw = first_note.split("---", maxsplit=2)[1]
    fm = yaml.safe_load(frontmatter_raw)
    assert fm["citekey"] == "silva2024test"
    assert fm["status"] == "a-ler"
    assert fm["pdf"] == "[[silva2024test.pdf]]"
    assert "## Por que ler" in first_note
    assert "## Anotações do Zotero" in first_note
    assert "## Tarefas" in first_note
    assert "## Conteúdo do Artigo" in first_note
    assert first_note.index("## Anotações do Zotero") < first_note.index("## Tarefas")
    assert first_note.index("## Tarefas") < first_note.index("## Conteúdo do Artigo")

    edited_note = first_note.replace(
        "## Por que ler\n\n",
        "## Por que ler\nImportante para o capítulo 2.\n\n",
    )
    updated_doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="docling",
        markdown="## Introduction\n\nUpdated body text.",
        metadata=doc.metadata,
    )
    regenerated = renderer.render(
        updated_doc,
        "silva2024test",
        existing_note_content=edited_note,
    )
    assert "Importante para o capítulo 2." in regenerated
    assert "Updated body text." in regenerated


def test_article_mode_omits_obsidian_reading_diary_sections() -> None:
    renderer = JinjaNoteRenderer(
        NoteConfig(),
        PathsConfig(),
        PdfAction.COPY,
        mode=NoteMode.ARTICLE,
    )
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown="## 1. Introduction\n\nClean reference body.",
        metadata=Metadata(
            title="Theoretical Reference Paper",
            authors=["Doe, Jane"],
            year=2025,
            abstract="Reference abstract.",
        ),
    )

    rendered = renderer.render(doc, "doe2025theoretical")
    assert "## Por que ler" not in rendered
    assert "## O que eu achei" not in rendered
    assert "## Anotações do Zotero" not in rendered
    assert "## Tarefas" not in rendered
    assert "# Theoretical Reference Paper" in rendered
    assert "Clean reference body." in rendered
    fm = yaml.safe_load(rendered.split("---", maxsplit=2)[1])
    assert "status" not in fm
    assert "leitura/artigo" not in fm["tags"]


def test_end_to_end_pipeline_writes_expected_article_bundle(
    sample_minimal_pdf: Path,
    tmp_path: Path,
) -> None:
    cfg = AppConfig()
    output_root = tmp_path / "Leituras" / "Artigos"

    pipeline = ConversionPipeline(
        backend=_FakeBackend(),
        citekey_generator=BetterBibTexCitekeyGenerator(cfg.citekey),
        note_renderer=JinjaNoteRenderer(cfg.note, cfg.paths, cfg.conversion.pdf_action),
        article_writer=FilesystemArticleWriter(cfg, pdf_compressor=PypdfCompressor()),
        default_output_root=output_root,
    )

    result = pipeline.run(sample_minimal_pdf)
    assert result.citekey == "smith2024edge"
    assert result.output_dir == output_root / "smith2024edge"
    assert result.note_path.is_file()
    assert result.meta_path.is_file()
    assert result.report_path.is_file()
    assert result.pdf_path is not None and result.pdf_path.is_file()
    assert result.figures_dir is not None and result.figures_dir.is_dir()

    meta = json.loads(result.meta_path.read_text(encoding="utf-8"))
    assert meta["citekey"] == "smith2024edge"
    assert meta["backend"] == "docling"
    assert meta["metadata"]["doi"] == "10.1234/edge.2024.001"
