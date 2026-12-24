"""Shared factory assembling ConversionPipeline from AppConfig (used by CLI and Web UI)."""

from __future__ import annotations

from collections.abc import Callable

from anypdf2md.backends.registry import create_default_registry
from anypdf2md.config.settings import AppConfig, NoteMode
from anypdf2md.llm import OpenAICompatibleClient, SelectiveVisionLlmReviewer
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
from anypdf2md.services.citekey import BetterBibTexCitekeyGenerator
from anypdf2md.services.citekey_resolver import FilesystemCitekeyResolver
from anypdf2md.services.html_renderer import JinjaHtmlRenderer
from anypdf2md.services.pdf_compressor import PypdfCompressor
from anypdf2md.services.pipeline import ConversionPipeline
from anypdf2md.services.renderer import JinjaNoteRenderer
from anypdf2md.services.writer import FilesystemArticleWriter


def build_pipeline(
    config: AppConfig,
    *,
    backend_override: str | None = None,
    mode: NoteMode | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> ConversionPipeline:
    """Assemble a fully wired ConversionPipeline honoring AppConfig and note mode."""
    if config.llm.enabled:
        # Fail before a long conversion, not after it
        OpenAICompatibleClient(config.llm).validate_config()

    resolved_mode = mode or config.conversion.default_mode
    registry = create_default_registry()
    preferred = backend_override or config.conversion.backend
    backend = registry.resolve(
        preferred_name=preferred,
        config=config.conversion,
        fallback_names=config.conversion.fallback_backends,
    )
    return ConversionPipeline(
        backend=backend,
        citekey_generator=BetterBibTexCitekeyGenerator(config.citekey),
        citekey_resolver=FilesystemCitekeyResolver(),
        note_renderer=JinjaNoteRenderer(
            note_config=config.note,
            paths_config=config.paths,
            pdf_action=config.conversion.pdf_action,
            mode=resolved_mode,
        ),
        article_writer=FilesystemArticleWriter(
            config=config,
            pdf_compressor=PypdfCompressor(),
        ),
        post_processors=(
            AcademicNoisePostProcessor(),
            AcademicStructurePostProcessor(),
            FigureAndTablePostProcessor(),
            PageAlignmentPostProcessor(),
        ),
        metadata_extractors=(
            LocalAcademicMetadataExtractor(),
            CrossRefDoiMetadataExtractor(config.metadata),
        ),
        quality_checkers=(
            ReadingOrderChecker(),
            TableQualityChecker(),
            FigureCaptionChecker(),
            ReferencesChecker(),
            FrontmatterQualityChecker(),
        ),
        llm_reviewer=SelectiveVisionLlmReviewer(
            config.llm,
            on_progress=on_progress,
        ),
        html_renderer=JinjaHtmlRenderer(config.paths),
        default_output_root=config.paths.resolve_output_root(
            reading_mode=(resolved_mode == NoteMode.READING)
        ),
    )
