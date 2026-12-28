"""Main conversion pipeline orchestrator depending solely on domain protocols (DIP)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from anypdf2md.domain.models import ConversionResult, QualityIssue, ReviewEdit
from anypdf2md.domain.protocols import (
    ArticleWriter,
    CitekeyGenerator,
    CitekeyResolver,
    HtmlRenderer,
    LlmReviewer,
    MetadataExtractor,
    NoteRenderer,
    NoteValidator,
    PdfBackend,
    PostProcessor,
    PreflightBackend,
    QualityChecker,
)
from anypdf2md.services.file_hash import sha256_of_file
from anypdf2md.services.path_length import fit_key


class ConversionPipeline:
    """Coordinates PDF extraction, post-processing, QA, optional LLM review, and writing."""

    def __init__(
        self,
        backend: PdfBackend,
        citekey_generator: CitekeyGenerator,
        note_renderer: NoteRenderer,
        article_writer: ArticleWriter,
        *,
        citekey_resolver: CitekeyResolver | None = None,
        post_processors: Sequence[PostProcessor] = (),
        metadata_extractors: Sequence[MetadataExtractor] = (),
        quality_checkers: Sequence[QualityChecker] = (),
        finalizers: Sequence[PostProcessor] = (),
        note_validator: NoteValidator | None = None,
        llm_reviewer: LlmReviewer | None = None,
        html_renderer: HtmlRenderer | None = None,
        default_output_root: Path | None = None,
        on_notice: Callable[[str], None] | None = None,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        """`before_write` can raise to give up a conversion before anything is saved."""
        self._backend = backend
        self._citekey_generator = citekey_generator
        self._citekey_resolver = citekey_resolver
        self._note_renderer = note_renderer
        self._article_writer = article_writer
        self._post_processors = list(post_processors)
        self._metadata_extractors = list(metadata_extractors)
        self._quality_checkers = list(quality_checkers)
        self._finalizers = list(finalizers)
        self._note_validator = note_validator
        self._llm_reviewer = llm_reviewer
        self._html_renderer = html_renderer
        self._default_output_root = default_output_root
        self._on_notice = on_notice
        self._before_write = before_write

    def run(
        self,
        pdf_path: Path,
        *,
        output_root: Path | None = None,
        review: bool = False,
        export_html: bool = False,
        citekey_override: str | None = None,
    ) -> ConversionResult:
        if citekey_override is not None:
            self._validate_citekey_override(citekey_override)

        resolved_pdf = pdf_path.expanduser().resolve()
        if not resolved_pdf.is_file():
            raise FileNotFoundError(f"PDF file not found: {resolved_pdf}")

        source_sha256 = sha256_of_file(resolved_pdf)
        notices = self._preflight(resolved_pdf)
        document = self._backend.convert(resolved_pdf)

        for processor in self._post_processors:
            document = processor.process(document)

        for extractor in self._metadata_extractors:
            document.metadata = extractor.extract(document)

        issues: list[QualityIssue] = []
        for checker in self._quality_checkers:
            issues.extend(checker.check(document))

        for finalizer in self._finalizers:
            document = finalizer.process(document)

        review_edits: list[ReviewEdit] = []
        reviewed_by_llm = False
        if review and self._llm_reviewer is not None:
            document, review_edits = self._llm_reviewer.review(document, issues)
            reviewed_by_llm = True

        citekey = citekey_override or self._citekey_generator.generate(
            document.metadata,
            resolved_pdf,
        )

        resolved_output_root = output_root or self._default_output_root
        if citekey_override is None and resolved_output_root is not None:
            citekey = fit_key(citekey, resolved_output_root)
        if (
            citekey_override is None
            and self._citekey_resolver is not None
            and resolved_output_root is not None
        ):
            unique_citekey = self._citekey_resolver.resolve(
                citekey,
                document.metadata,
                resolved_pdf,
                resolved_output_root,
            )
            if unique_citekey != citekey:
                document.warnings.append(
                    f"Citekey '{citekey}' already belongs to a different paper; "
                    f"saved as '{unique_citekey}'."
                )
                citekey = unique_citekey

        existing_note_content = self._read_existing_note(citekey, resolved_output_root)
        note_markdown = self._note_renderer.render(
            document,
            citekey,
            reviewed_by_llm=reviewed_by_llm,
            existing_note_content=existing_note_content,
        )
        if self._note_validator is not None:
            issues.extend(self._note_validator.validate(note_markdown))

        html_content: str | None = None
        if export_html and self._html_renderer is not None:
            html_content = self._html_renderer.render(document, citekey)

        document.source_sha256 = source_sha256
        if self._before_write is not None:
            self._before_write()
        result = self._article_writer.write(
            document=document,
            citekey=citekey,
            note_markdown=note_markdown,
            issues=issues,
            review_edits=review_edits,
            reviewed_by_llm=reviewed_by_llm,
            html_content=html_content,
            output_root=resolved_output_root,
        )
        result.notices = notices
        return result

    def _preflight(self, pdf_path: Path) -> list[str]:
        if not isinstance(self._backend, PreflightBackend):
            return []
        notices = self._backend.preflight(pdf_path)
        if self._on_notice is not None:
            for notice in notices:
                self._on_notice(notice)
        return notices

    @staticmethod
    def _validate_citekey_override(citekey: str) -> None:
        """Reject keys that would place the article outside the output root."""
        if not citekey.strip(". ") or any(char in citekey for char in "/\\\0"):
            raise ValueError(f"Invalid citekey {citekey!r}: it must be a plain folder name.")

    @staticmethod
    def _read_existing_note(citekey: str, output_root: Path | None) -> str | None:
        if output_root is None:
            return None
        candidate = output_root.expanduser() / citekey / f"{citekey}.md"
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
        return None
