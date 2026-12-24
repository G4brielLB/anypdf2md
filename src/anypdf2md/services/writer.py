"""Filesystem writer producing the per-article Obsidian folder layout."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

from anypdf2md.config.settings import AppConfig, PdfAction
from anypdf2md.domain.models import (
    ConversionResult,
    Document,
    QualityIssue,
    ReviewEdit,
)
from anypdf2md.domain.protocols import PdfCompressor, ReportRenderer
from anypdf2md.services.file_hash import sha256_of_file
from anypdf2md.services.report import MarkdownReportRenderer
from anypdf2md.services.user_edits import back_up, recorded_hashes, was_edited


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
        figures_dir = article_dir / "figures"
        article_dir.mkdir(parents=True, exist_ok=True)
        figures_dir.mkdir(parents=True, exist_ok=True)

        note_path = article_dir / f"{citekey}.md"
        meta_path = article_dir / "meta.json"
        known_hashes = recorded_hashes(meta_path)
        if was_edited(note_path, known_hashes):
            backup = back_up(note_path)
            document.warnings.append(
                f"The note had changes, so the previous version was kept as {backup.name}."
            )
        note_path.write_text(note_markdown, encoding="utf-8")

        html_path: Path | None = None
        if html_content is not None:
            html_path = article_dir / f"{citekey}.html"
            html_path.write_text(html_content, encoding="utf-8")

        for fig in document.figures:
            if fig.image_bytes:
                (figures_dir / fig.filename).write_bytes(fig.image_bytes)

        source_hash = sha256_of_file(document.source_pdf)
        stored_pdf = article_dir / f"{citekey}.pdf"
        if (
            self._config.conversion.pdf_action != PdfAction.NONE
            and not stored_pdf.is_symlink()
            and was_edited(stored_pdf, known_hashes)
            and sha256_of_file(stored_pdf) != source_hash
        ):
            backup = back_up(stored_pdf)
            document.warnings.append(
                f"The stored PDF had changes, so it was kept as {backup.name}."
            )
        pdf_path, orig_bytes, final_bytes = self._handle_source_pdf(document.source_pdf, stored_pdf)
        generated = [note_path, *([pdf_path] if pdf_path and not pdf_path.is_symlink() else [])]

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
            "generated_sha256": {path.name: sha256_of_file(path) for path in generated},
            "generated_at": datetime.now(UTC).isoformat(),
            "metadata": document.metadata.to_dict(),
        }
        meta_path.write_text(
            json.dumps(meta_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        report_path = article_dir / "conversion-report.md"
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
        report_path.write_text(self._report_renderer.render(result), encoding="utf-8")
        return result

    def _handle_source_pdf(
        self,
        source_pdf: Path,
        destination_pdf: Path,
    ) -> tuple[Path | None, int, int]:
        action = self._config.conversion.pdf_action
        orig_bytes = source_pdf.stat().st_size if source_pdf.exists() else 0

        if action == PdfAction.NONE:
            return None, orig_bytes, 0

        source_pdf = source_pdf.resolve()
        if destination_pdf.is_symlink():
            destination_pdf.unlink()
        elif destination_pdf.exists() and destination_pdf.samefile(source_pdf):
            # Reconverting the PDF stored in this folder: it is the only copy, keep it as is
            return destination_pdf, orig_bytes, orig_bytes

        if action == PdfAction.SYMLINK:
            if destination_pdf.exists():
                destination_pdf.unlink()
            try:
                destination_pdf.symlink_to(source_pdf)
            except OSError:  # Windows only allows links in developer mode
                shutil.copy2(source_pdf, destination_pdf)
            return destination_pdf, orig_bytes, orig_bytes

        if self._config.conversion.compress_pdf and self._pdf_compressor is not None:
            orig_bytes, final_bytes = self._pdf_compressor.compress(source_pdf, destination_pdf)
            return destination_pdf, orig_bytes, final_bytes

        shutil.copy2(source_pdf, destination_pdf)
        return destination_pdf, orig_bytes, orig_bytes
