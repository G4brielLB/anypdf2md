"""Filesystem writer producing the per-article Obsidian folder layout."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from anypdf2md import __version__
from anypdf2md.config.settings import AppConfig, PdfAction
from anypdf2md.domain.models import (
    ConversionResult,
    Document,
    QualityIssue,
    ReviewEdit,
)
from anypdf2md.domain.protocols import PdfCompressor, ReportRenderer
from anypdf2md.services.file_hash import SourceChangedError, sha256_of_file
from anypdf2md.services.report import MarkdownReportRenderer
from anypdf2md.services.saved_warnings import collect_warnings
from anypdf2md.services.text_settings import text_settings
from anypdf2md.services.user_edits import back_up, recorded_hashes, was_edited

# A folder with this prefix is a conversion that did not finish writing
TEMPORARY_PREFIX = ".anypdf2md-"
_BACKUP_FOLDER = "earlier files"
_UNDO_ATTEMPTS = 5
_UNDO_WAIT_SECONDS = 0.2


class FilesystemArticleWriter:
    """Writes `<output_root>/<citekey>/` with note, figures, PDF, meta.json, and report."""

    def __init__(
        self,
        config: AppConfig,
        pdf_compressor: PdfCompressor | None = None,
        report_renderer: ReportRenderer | None = None,
    ) -> None:
        self._config = config
        self._report_renderer = report_renderer or MarkdownReportRenderer()
        self._pdf_compressor = pdf_compressor

    def write(
        self,
        document: Document,
        citekey: str,
        note_markdown: str,
        issues: list[QualityIssue],
        review_edits: list[ReviewEdit],
        *,
        reviewed_by_llm: bool = False,
        html_content: str | None = None,
        output_root: Path | None = None,
    ) -> ConversionResult:
        base_dir = (
            output_root.expanduser()
            if output_root is not None
            else self._config.paths.resolve_output_root()
        )
        article_dir = base_dir / citekey
        note_path = article_dir / f"{citekey}.md"
        html_path = article_dir / f"{citekey}.html" if html_content is not None else None
        meta_path = article_dir / "meta.json"
        report_path = article_dir / "conversion-report.md"
        stored_pdf = article_dir / f"{citekey}.pdf"
        figures_dir = article_dir / "figures"
        figures_dir.mkdir(parents=True, exist_ok=True)

        # Everything is written apart first, so a full disk or a crash never damages a good result
        with tempfile.TemporaryDirectory(
            prefix=TEMPORARY_PREFIX, dir=base_dir, ignore_cleanup_errors=True
        ) as temporary:
            staging = Path(temporary) / "new"
            (staging / figures_dir.name).mkdir(parents=True)
            staged_note = staging / note_path.name
            staged_note.write_text(note_markdown, encoding="utf-8")
            if html_path is not None and html_content is not None:
                (staging / html_path.name).write_text(html_content, encoding="utf-8")
            for fig in document.figures:
                if fig.image_bytes:
                    (staging / figures_dir.name / fig.filename).write_bytes(fig.image_bytes)
            pdf_path, orig_bytes, final_bytes = self._stage_pdf(
                document.source_pdf, staging / stored_pdf.name, stored_pdf
            )
            # Read after the copy, so the text, the copy, and the hash are of the same file
            source_hash = sha256_of_file(document.source_pdf)
            if document.source_sha256 and source_hash != document.source_sha256:
                raise SourceChangedError(
                    f"{document.source_pdf.name} was changed or replaced during the conversion."
                )
            self._keep_user_edits(document, note_path, stored_pdf, meta_path, source_hash)

            generated = {note_path.name: sha256_of_file(staged_note)}
            if pdf_path is not None:
                staged_pdf = staging / pdf_path.name
                kept = staged_pdf if staged_pdf.exists() or staged_pdf.is_symlink() else pdf_path
                if not kept.is_symlink():
                    generated[pdf_path.name] = sha256_of_file(kept)
            meta_payload = {
                "citekey": citekey,
                "source_pdf": str(document.source_pdf),
                "source_sha256": source_hash,
                "backend": document.backend_name,
                "page_count": document.page_count,
                "figure_count": len(document.figures),
                "table_count": len(document.tables),
                "section_count": len(document.sections),
                "elapsed_seconds": round(document.elapsed_seconds, 3),
                "reviewed_by_llm": reviewed_by_llm,
                "pdf_original_bytes": orig_bytes,
                "pdf_final_bytes": final_bytes,
                "generated_sha256": generated,
                "generated_at": datetime.now(UTC).isoformat(),
                "anypdf2md_version": __version__,
                "settings": text_settings(self._config.conversion),
                "warnings": [w.to_dict() for w in collect_warnings(document.warnings, issues)],
                "continued_pages": sorted(document.continued_pages),
                "metadata": document.metadata.to_dict(),
            }
            (staging / meta_path.name).write_text(
                json.dumps(meta_payload, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            result = ConversionResult(
                citekey=citekey,
                document=document,
                output_dir=article_dir,
                note_path=note_path,
                meta_path=meta_path,
                report_path=report_path,
                html_path=html_path,
                pdf_path=pdf_path,
                figures_dir=figures_dir,
                issues=list(issues),
                review_edits=list(review_edits),
                reviewed_by_llm=reviewed_by_llm,
                pdf_original_bytes=orig_bytes,
                pdf_final_bytes=final_bytes,
            )
            (staging / report_path.name).write_text(
                self._report_renderer.render(result), encoding="utf-8"
            )
            replace_files(staging, article_dir, Path(temporary) / "old")
        return result

    @staticmethod
    def _keep_user_edits(
        document: Document, note_path: Path, stored_pdf: Path, meta_path: Path, source_hash: str
    ) -> None:
        known_hashes = recorded_hashes(meta_path)
        if was_edited(note_path, known_hashes):
            backup = back_up(note_path)
            document.warnings.append(
                f"The note had changes, so the previous version was kept as {backup.name}."
            )
        if (
            not stored_pdf.is_symlink()
            and was_edited(stored_pdf, known_hashes)
            and sha256_of_file(stored_pdf) != source_hash
        ):
            backup = back_up(stored_pdf)
            document.warnings.append(
                f"The stored PDF had changes, so it was kept as {backup.name}."
            )

    def _stage_pdf(
        self, source_pdf: Path, staged_pdf: Path, stored_pdf: Path
    ) -> tuple[Path | None, int, int]:
        """Prepare the copy of the PDF. Nothing is staged when the stored one must stay."""
        action = self._config.conversion.pdf_action
        orig_bytes = source_pdf.stat().st_size if source_pdf.exists() else 0
        if action == PdfAction.NONE:
            return None, orig_bytes, 0

        source_pdf = source_pdf.resolve()
        if not stored_pdf.is_symlink() and stored_pdf.exists() and stored_pdf.samefile(source_pdf):
            # Reconverting the PDF stored in this folder: it is the only copy, keep it as is
            return stored_pdf, orig_bytes, orig_bytes

        if action == PdfAction.SYMLINK:
            try:
                staged_pdf.symlink_to(source_pdf)
            except OSError:  # Windows only allows links in developer mode
                shutil.copy2(source_pdf, staged_pdf)
            return stored_pdf, orig_bytes, orig_bytes

        if self._config.conversion.compress_pdf and self._pdf_compressor is not None:
            orig_bytes, final_bytes = self._pdf_compressor.compress(source_pdf, staged_pdf)
            return stored_pdf, orig_bytes, final_bytes

        shutil.copy2(source_pdf, staged_pdf)
        return stored_pdf, orig_bytes, orig_bytes


def replace_files(new: Path, destination: Path, old: Path) -> None:
    """Move every file of `new` into `destination`, or leave `destination` as it was.

    On Windows, a file that is open in another program cannot be replaced.
    """
    done: list[tuple[Path, Path | None]] = []
    try:
        for source in sorted(
            path for path in new.rglob("*") if path.is_symlink() or path.is_file()
        ):
            name = source.relative_to(new)
            target, previous = destination / name, old / name
            has_previous = target.is_symlink() or target.exists()
            if has_previous:
                previous.parent.mkdir(parents=True, exist_ok=True)
                target.replace(previous)
            done.append((target, previous if has_previous else None))
            source.replace(target)
    except OSError as exc:
        # Another program may lock each file for a moment, so one failure must not stop the others
        stuck = [item for item in reversed(done) if not _undo(*item)]
        kept = [previous for _, previous in stuck if previous is not None]
        if not kept:
            raise
        backup = _free_name(destination / _BACKUP_FOLDER)
        for previous in kept:
            saved = backup / previous.relative_to(old)
            saved.parent.mkdir(parents=True, exist_ok=True)
            if not _undo(saved, previous):
                with suppress(OSError):  # A file that cannot be moved can often be read
                    shutil.copy2(previous, saved)
        raise OSError(
            f"{exc}. Some files of the earlier result are locked by another program, so this "
            f"folder now mixes two conversions. The earlier files are in {backup}. Close the "
            "programs that use them and convert the PDF again."
        ) from exc


def _undo(target: Path, previous: Path | None) -> bool:
    for attempt in range(_UNDO_ATTEMPTS):
        if attempt:
            time.sleep(_UNDO_WAIT_SECONDS)
        try:
            if previous is None:
                target.unlink(missing_ok=True)
            else:
                previous.replace(target)
            return True
        except OSError:
            continue
    return False


def _free_name(folder: Path) -> Path:
    number, path = 1, folder
    while path.exists():
        number += 1
        path = folder.with_name(f"{folder.name} {number}")
    return path
