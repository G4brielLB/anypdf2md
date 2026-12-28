"""Shared factory assembling ConversionPipeline from AppConfig (used by CLI and Web UI)."""

from __future__ import annotations

from collections.abc import Callable

from anypdf2md.backends.registry import create_default_registry
from anypdf2md.config.settings import AppConfig, DocumentType, NoteMode
from anypdf2md.domain.protocols import (
    CitekeyGenerator,
    CitekeyResolver,
    MetadataExtractor,
    PostProcessor,
    QualityChecker,
)
from anypdf2md.llm import OpenAICompatibleClient, SelectiveVisionLlmReviewer
from anypdf2md.metadata import (
    CrossRefDoiMetadataExtractor,
    GeneralMetadataExtractor,
    LocalAcademicMetadataExtractor,
)
from anypdf2md.plugins import (
    METADATA_EXTRACTORS_GROUP,
    POST_PROCESSORS_GROUP,
    QUALITY_CHECKERS_GROUP,
    build_plugins,
)
from anypdf2md.postprocess import (
    AcademicNoisePostProcessor,
    AcademicStructurePostProcessor,
    ActiveContentPostProcessor,
    FigureAndTablePostProcessor,
    PageAlignmentPostProcessor,
    PageMarkerPostProcessor,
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
from anypdf2md.services.filename_key import FilenameKeyGenerator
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
    keep_every_pdf: bool = False,
    before_write: Callable[[], None] | None = None,
) -> ConversionPipeline:
    """Assemble a fully wired ConversionPipeline from AppConfig.

    With `keep_every_pdf`, two versions of a paper never replace each other.
    """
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
        citekey_generator=_citekey_generator(config),
        citekey_resolver=_citekey_resolver(config, keep_every_pdf=keep_every_pdf),
        note_renderer=JinjaNoteRenderer(
            note_config=config.note,
            paths_config=config.paths,
            pdf_action=config.conversion.pdf_action,
            mode=mode,
            document_type=config.conversion.document_type,
        ),
        article_writer=FilesystemArticleWriter(
            config=config,
            pdf_compressor=PypdfCompressor(),
            report_renderer=MarkdownReportRenderer(review_policy),
        ),
        post_processors=_post_processors(config),
        metadata_extractors=_metadata_extractors(config),
        quality_checkers=_quality_checkers(config),
        finalizers=(PageMarkerPostProcessor(),) if config.conversion.page_markers else (),
        note_validator=FrontmatterNoteValidator(),
        llm_reviewer=SelectiveVisionLlmReviewer(
            config.llm,
            on_progress=on_progress,
            review_policy=review_policy,
        ),
        html_renderer=JinjaHtmlRenderer(config.paths),
        on_notice=on_progress,
        before_write=before_write,
        default_output_root=config.paths.resolve_output_root(
            reading_mode=(mode == NoteMode.READING)
        ),
    )


def _is_paper(config: AppConfig) -> bool:
    return config.conversion.document_type == DocumentType.PAPER


def _citekey_generator(config: AppConfig) -> CitekeyGenerator:
    if _is_paper(config):
        return BetterBibTexCitekeyGenerator(config.citekey)
    return FilenameKeyGenerator()


def _citekey_resolver(config: AppConfig, *, keep_every_pdf: bool) -> CitekeyResolver:
    if _is_paper(config):
        return FilesystemCitekeyResolver(match_bibliography=not keep_every_pdf)
    return FilesystemCitekeyResolver(match_bibliography=False, separator="-")


def _post_processors(config: AppConfig) -> list[PostProcessor]:
    return [
        AcademicNoisePostProcessor(keep_last_copy=not _is_paper(config)),
        AcademicStructurePostProcessor(),
        FigureAndTablePostProcessor(),
        *build_plugins(POST_PROCESSORS_GROUP, config.plugins.post_processors, config),
        ActiveContentPostProcessor(),
        # Last, because it records where each page starts in the final text
        PageAlignmentPostProcessor(),
    ]


def _metadata_extractors(config: AppConfig) -> list[MetadataExtractor]:
    extractors: list[MetadataExtractor] = (
        [LocalAcademicMetadataExtractor(), CrossRefDoiMetadataExtractor(config.metadata)]
        if _is_paper(config)
        else [GeneralMetadataExtractor()]
    )
    names = config.plugins.metadata_extractors
    return [*extractors, *build_plugins(METADATA_EXTRACTORS_GROUP, names, config)]


def _quality_checkers(config: AppConfig) -> list[QualityChecker]:
    is_paper = _is_paper(config)
    checkers: list[QualityChecker] = [
        ReadingOrderChecker(),
        TableQualityChecker(),
        FigureCaptionChecker(require_captions=is_paper),
        FrontmatterQualityChecker(require_bibliography=is_paper),
    ]
    if is_paper:
        checkers.append(ReferencesChecker())
    names = config.plugins.quality_checkers
    return [*checkers, *build_plugins(QUALITY_CHECKERS_GROUP, names, config)]
