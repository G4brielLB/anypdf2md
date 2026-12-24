"""Shared factory assembling ConversionPipeline from AppConfig (used by CLI and Web UI)."""

from __future__ import annotations

from collections.abc import Callable

from anypdf2md.backends.registry import create_default_registry
from anypdf2md.config.settings import AppConfig, NoteMode
from anypdf2md.llm import OpenAICompatibleClient, SelectiveVisionLlmReviewer
from anypdf2md.metadata import CrossRefDoiMetadataExtractor, LocalAcademicMetadataExtractor
from anypdf2md.plugins import (
    METADATA_EXTRACTORS_GROUP,
    POST_PROCESSORS_GROUP,
    QUALITY_CHECKERS_GROUP,
    build_plugins,
)
from anypdf2md.postprocess import (
    AcademicNoisePostProcessor,
    AcademicStructurePostProcessor,
    FigureAndTablePostProcessor,
    PageAlignmentPostProcessor,
)
from anypdf2md.quality import (
    FigureCaptionChecker,
    FrontmatterNoteValidator,
    FrontmatterQualityChecker,
    PageReviewPolicy,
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
from anypdf2md.services.report import MarkdownReportRenderer
from anypdf2md.services.writer import FilesystemArticleWriter


def build_pipeline(
    config: AppConfig,
    *,
    on_progress: Callable[[str], None] | None = None,
) -> ConversionPipeline:
    """Assemble a fully wired ConversionPipeline from AppConfig."""
    if config.llm.enabled:
        # Fail before a long conversion, not after it
        OpenAICompatibleClient(config.llm).validate_config()

    mode = config.conversion.default_mode
    registry = create_default_registry()
    backend = registry.resolve(
        preferred_name=config.conversion.backend,
        config=config.conversion,
        fallback_names=config.conversion.fallback_backends,
    )
    review_policy = PageReviewPolicy(config.quality)
    return ConversionPipeline(
        backend=backend,
        citekey_generator=BetterBibTexCitekeyGenerator(config.citekey),
        citekey_resolver=FilesystemCitekeyResolver(),
        note_renderer=JinjaNoteRenderer(
            note_config=config.note,
            paths_config=config.paths,
            pdf_action=config.conversion.pdf_action,
            mode=mode,
        ),
        article_writer=FilesystemArticleWriter(
            config=config,
            pdf_compressor=PypdfCompressor(),
            report_renderer=MarkdownReportRenderer(review_policy),
        ),
        post_processors=(
            AcademicNoisePostProcessor(),
            AcademicStructurePostProcessor(),
            FigureAndTablePostProcessor(),
            *build_plugins(POST_PROCESSORS_GROUP, config.plugins.post_processors, config),
            PageAlignmentPostProcessor(),
        ),
        metadata_extractors=(
            LocalAcademicMetadataExtractor(),
            CrossRefDoiMetadataExtractor(config.metadata),
            *build_plugins(METADATA_EXTRACTORS_GROUP, config.plugins.metadata_extractors, config),
        ),
        quality_checkers=(
            ReadingOrderChecker(),
            TableQualityChecker(),
            FigureCaptionChecker(),
            ReferencesChecker(),
            FrontmatterQualityChecker(),
            *build_plugins(QUALITY_CHECKERS_GROUP, config.plugins.quality_checkers, config),
        ),
        note_validator=FrontmatterNoteValidator(),
        llm_reviewer=SelectiveVisionLlmReviewer(
            config.llm,
            on_progress=on_progress,
            review_policy=review_policy,
        ),
        html_renderer=JinjaHtmlRenderer(config.paths),
        default_output_root=config.paths.resolve_output_root(
            reading_mode=(mode == NoteMode.READING)
        ),
    )
