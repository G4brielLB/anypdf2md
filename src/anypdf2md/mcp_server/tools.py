"""What each MCP tool does. It does not depend on the MCP SDK."""

from __future__ import annotations

import base64
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from anypdf2md.config.settings import AppConfig, DocumentType, NoteMode
from anypdf2md.mcp_server.active_conversion import ActiveConversion, active_conversion
from anypdf2md.mcp_server.child_process import ChildProcess, Message
from anypdf2md.mcp_server.conversions import ConversionQueue, ConversionRequest, Job, JobState
from anypdf2md.mcp_server.engine import (
    Tier,
    is_present,
    may_be_ready,
    not_ready_message,
    upgraded_tier,
)
from anypdf2md.mcp_server.errors import UserError
from anypdf2md.mcp_server.input_path import resolve_pdf
from anypdf2md.mcp_server.library import (
    DocumentLibrary,
    StoredDocument,
    document_id_of,
    sha256_of_pdf,
)
from anypdf2md.mcp_server.messages import (
    TECHNICAL_DETAIL,
    all_warnings,
    describe_document,
    describe_job,
    details_block,
    document_block,
    document_notes,
    name_lines,
    one_line,
    page_label,
    page_list,
    sorted_warnings,
    warning_line,
    warnings_for_pages,
)
from anypdf2md.mcp_server.search import SearchHit, normalize, search
from anypdf2md.mcp_server.setup_tools import SetupTools, onedrive_warning
from anypdf2md.services.options import ConversionOptions
from anypdf2md.services.text_settings import changed_settings

_IMAGE_MODULE = "anypdf2md.mcp_server.image_worker"
_WARNINGS_PER_CALL = 50
_MAX_QUERY_CHARS = 300
_CONTINUES = (
    "The conversion continues in the background while the application is open. Call "
    "check_conversion with this document_id to follow it, or stop_conversion to cancel it."
)


class DocumentTools:
    """Settings are loaded on every call, so a change in the file is used without a restart."""

    def __init__(self, load_config: Callable[[], AppConfig], queue: ConversionQueue) -> None:
        self._load_config = load_config
        self._queue = queue
        self._setup = SetupTools(self._config)

    def start_setup(self, tier: Tier = Tier.BASIC, user_agreed: bool = False) -> str:
        return self._setup.start_setup(tier, user_agreed)

    def get_status(self) -> str:
        return self._setup.get_status()

    def is_setting_up(self) -> bool:
        return self._setup.is_running()

    def convert_pdf(
        self, file_path: str, document_type: DocumentType | None = None, reconvert: bool = False
    ) -> str:
        config = self._config()
        pdf_path = resolve_pdf(file_path, allow_network=config.mcp.allow_network_paths)
        document_id = document_id_of(sha256_of_pdf(pdf_path))
        config = _conversion_config(config, document_type)

        active = self._queue.get(document_id)
        if active is not None and active.is_active:
            return self._describe_active(active)
        output_dir = config.mcp.resolve_output_dir(config.paths)
        elsewhere = self._elsewhere(output_dir, document_id)
        if elsewhere is not None:
            return elsewhere
        existing = self._library(config).find(document_id)
        if existing is not None and not reconvert:
            return self._describe_done(
                existing,
                "ALREADY CONVERTED: this same PDF was converted before, so the saved result is "
                "ready to read.",
                _differences(existing, config),
            )
        if not may_be_ready(config):
            raise UserError(not_ready_message(config))
        job = self._queue.submit(
            ConversionRequest(document_id, pdf_path, output_dir, config, reconvert),
            max_queued=config.mcp.max_queued,
        )
        return "\n".join([self._describe_active(job), *onedrive_warning(output_dir)])

    def is_converting(self, document_id: str) -> bool:
        job = self._queue.get(document_id)
        if job is not None:
            return job.is_active
        config = self._config()
        active = active_conversion(config.mcp.resolve_output_dir(config.paths))
        return active is not None and active.document_id == document_id.strip().lower()

    def check_conversion(self, document_id: str, first_warning: int = 1) -> str:
        job = self._queue.get(document_id)
        if job is not None and job.is_active:
            return self._describe_active(job)
        config = self._config()
        elsewhere = self._elsewhere(
            config.mcp.resolve_output_dir(config.paths), document_id.strip().lower()
        )
        if elsewhere is not None:
            return elsewhere
        document = self._library(config).find(document_id)
        if document is None:
            if job is not None and job.state != JobState.DONE:
                return self._describe_job(job)
            if job is not None:
                raise UserError(
                    "The conversion finished, but its result was not found. The output folder may "
                    "have been moved. Convert it again with convert_pdf."
                )
            raise UserError(
                f"No conversion with the id '{one_line(document_id, 40)}' is running or saved. If "
                "the application was closed during a conversion, it was cancelled: call "
                "convert_pdf again. list_documents shows the documents that are ready."
            )
        if (
            job is not None
            and job.state != JobState.DONE
            and not document.is_newer_than(job.request.requested_at)
        ):
            return (
                f"{self._describe_job(job)}\n"
                "The result of an earlier conversion is still available to read."
            )
        if first_warning > 1:
            return _more_warnings(document, first_warning)
        notices = [f"NOTE: {one_line(text, 400)}" for text in job.notices] if job else []
        return self._describe_done(document, "DONE: ready to read.", notices)

    def stop_conversion(self, document_id: str) -> str:
        job = self._queue.get(document_id)
        if not self._queue.cancel(document_id):
            if self.is_converting(document_id):
                raise UserError(
                    "Another application started this conversion, so it can only be stopped there."
                )
            raise UserError("This document is not being converted, so there is nothing to stop.")
        assert job is not None
        document = self._library(self._config()).find(document_id)
        if document is not None and document.is_newer_than(job.request.requested_at):
            return "The conversion finished before it could be stopped, so its result was saved."
        return self._describe_job(job) + (
            "\nThe result of an earlier conversion is still available to read." if document else ""
        )

    def list_documents(self, name_contains: str = "", skip: int = 0) -> str:
        config = self._config()
        library = self._library(config)
        wanted = normalize(name_contains)
        documents = [
            document
            for document in library.documents()
            if wanted in normalize(f"{document.title} {document.file_name}")
        ]
        lines = [self._describe_job(job) for job in self._queue.active_jobs()]
        other = active_conversion(library.root)
        if other is not None and self._queue.get(other.document_id) is None:
            lines += [_describe_elsewhere(other)]
        shown = documents[skip : skip + config.mcp.max_list_items]
        if not documents:
            lines.append(
                "No converted documents"
                + (" match that name." if wanted else " yet. Use convert_pdf to convert a PDF.")
            )
            return "\n".join(lines)
        if not shown:
            lines.append(f"There are only {len(documents)} document(s). Use a smaller skip.")
            return "\n".join(lines)
        lines.append(f"{len(documents)} converted document(s), newest first, in {library.root}:")
        lines.append(
            details_block(
                f"- {describe_document(document)}, converted {document.generated_at[:10]}, "
                f"{', '.join(name_lines(document))}"
                for document in shown
            )
        )
        if skip + len(shown) < len(documents):
            lines.append(f"There are more. Call list_documents with skip={skip + len(shown)}.")
        return "\n".join(lines)

    def get_outline(self, document_id: str, first_section: int = 1) -> str:
        config = self._config()
        document = self._library(config).get(document_id)
        text = document.text
        if first_section > max(len(text.sections), 1):
            raise UserError(f"This document has only {len(text.sections)} section(s).")
        rows: list[str] = []
        size, next_section = 0, 0
        for section in text.sections[max(first_section, 1) - 1 :]:
            pages = text.pages_between(section.start, section.end)
            where = f"pages {pages[0]}-{pages[1]}" if pages else "page unknown"
            row = (
                f"{section.number}. {'  ' * (section.level - 1)}{one_line(section.title)} "
                f"[{where}, {section.end - section.start} characters]"
            )
            size += len(row) + 1
            if size > config.mcp.max_result_chars:
                next_section = section.number
                break
            rows.append(row)

        lines = [f"Outline of {describe_document(document)}", *document_notes(document)]
        details = name_lines(document)
        if first_section <= 1:
            warnings = all_warnings(document)
            lines += warnings.statements
            lines.append(
                f"Converted with {document.backend} on {document.generated_at[:10]}. "
                f"Total text: {len(text.text)} characters. Files: {document.folder}"
            )
            details += warnings.details
            known = document.figure_paths()
            figures = [
                f"{figure.name} (page {figure.page or 'unknown'})"
                for figure in text.figures()
                if figure.name in known
            ]
            if figures:
                details.append(f"figures: {one_line(', '.join(figures), 3000)}")
        lines.append(details_block(details))
        if rows:
            lines.append(document_block("\n".join(rows), f"1-{document.page_count}"))
        else:
            lines.append("No headings were found. Use read_pages or search_document instead.")
        if next_section:
            lines.append(f"CUT: call get_outline with first_section={next_section} for the rest.")
        return "\n".join(lines)

    def read_pages(
        self, document_id: str, first_page: int, last_page: int | None = None, start_at: int = 0
    ) -> str:
        config = self._config()
        document = self._library(config).get(document_id)
        text = document.text
        if not text.has_page_numbers:
            note = (
                "WARNING: this is not the page that was asked for. Without page numbers, the text "
                "is given from its beginning. Use search_document to find a part of it."
            )
            return self._read(
                document,
                0,
                len(text.text),
                start_at,
                "read_pages",
                f"first_page={first_page}",
                notes=[note] if first_page > 1 and not start_at else [],
            )
        last = min(last_page or first_page, document.page_count)
        if first_page > document.page_count or last < first_page:
            raise UserError(
                f"Pages {first_page}-{last_page or first_page} do not exist: this document has "
                f"pages 1 to {document.page_count}. These are positions in the PDF file, which can "
                "differ from the numbers printed on the paper."
            )
        found = text.range_of_pages(first_page, last)
        if found is None:
            warnings = warnings_for_pages(document, first_page, last)
            return "\n".join(
                [
                    f"Pages {first_page}-{last} of {describe_document(document)}",
                    *document_notes(document),
                    *warnings.statements,
                    details_block([*name_lines(document), *warnings.details]),
                ]
            )
        return self._read(
            document,
            *found,
            start_at,
            "read_pages",
            f"first_page={first_page}, last_page={last}",
            requested=(first_page, last),
        )

    def read_section(self, document_id: str, section: int, start_at: int = 0) -> str:
        document = self._library(self._config()).get(document_id)
        sections = document.text.sections
        if not 1 <= section <= len(sections):
            raise UserError(
                f"Section {section} does not exist: this document has {len(sections)} section(s). "
                "Use get_outline to see their numbers, or read_pages to read by page."
            )
        chosen = sections[section - 1]
        return self._read(
            document, chosen.start, chosen.end, start_at, "read_section", f"section={section}"
        )

    def search_document(self, document_id: str, query: str, skip: int = 0) -> str:
        config = self._config()
        document = self._library(config).get(document_id)
        if len(normalize(query)) < 2:
            raise UserError("The search text is too short. Use at least two letters or digits.")
        if len(query) > _MAX_QUERY_CHARS:
            raise UserError(
                f"The search text is too long. Use at most {_MAX_QUERY_CHARS} characters."
            )
        result = search(document.text.pages, query)
        shown = result.hits[skip : skip + config.mcp.max_search_results]
        lines = [f"Search in {describe_document(document)}", *document_notes(document)]
        if normalize(query) in normalize(document.title):
            lines.append("The title of the document has this text.")
        if not result.hits:
            lines.append(f"NOT FOUND: '{one_line(query)}'.")
            if result.pages_with_all_words:
                lines.append(
                    "The words appear, but not together, on page(s) "
                    f"{page_list(result.pages_with_all_words)}."
                )
            lines.append(
                "This does not prove that it is not in the PDF: words can be misread, cut, or "
                "missing, mainly in scans, stamps, and signatures. Try a shorter or different word."
            )
            warnings = all_warnings(document)
            lines += warnings.statements
            return "\n".join([*lines, details_block([*name_lines(document), *warnings.details])])
        pages = page_list(hit.page for hit in result.hits if hit.page)
        where = f" on page(s) {pages}" if pages else ""
        lines.append(
            f"{len(result.hits)} APPROXIMATE result(s){where}. The exact text was not found, so "
            "only letters and digits were compared, without spaces and punctuation."
            if result.approximate
            else f"{len(result.hits)} result(s){where}, whole words first."
        )
        if not shown:
            lines.append(f"There are no results after the first {len(result.hits)}.")
            return "\n".join(lines)
        rows = "\n".join(_hit_line(document, hit) for hit in shown)
        lines.append(document_block(rows, page_list(hit.page for hit in shown if hit.page)))
        if skip + len(shown) < len(result.hits):
            lines.append(
                f"There are more results. Call search_document with skip={skip + len(shown)}."
            )
        lines.append("Read the page with read_pages before relying on an excerpt.")
        return "\n".join(lines)

    def view_page(self, document_id: str, page: int) -> tuple[str, bytes, str]:
        """Return a description, the image, and its format."""
        config = self._config()
        document = self._library(config).get(document_id)
        if not 1 <= page <= document.page_count:
            raise UserError(f"This document has pages 1 to {document.page_count}.")
        if document.pdf_path is not None and not document.has_original_pdf():
            raise UserError(
                "The PDF stored with this document was changed or replaced after the conversion, "
                "so its pages may not match the text. Convert the new version with convert_pdf."
            )
        if document.pdf_path is None:
            raise UserError(
                "The PDF is not stored with this document, so its pages cannot be shown. Ask the "
                f"user to open page {page} of the original file in a PDF reader."
            )
        image, kind = _prepare_image(document.pdf_path, config, page)
        return f"Page {page} of {describe_document(document)}, as printed.", image, kind

    def view_figure(self, document_id: str, figure: str) -> tuple[str, bytes, str]:
        """Return a description, the image, and its format."""
        config = self._config()
        document = self._library(config).get(document_id)
        name = figure.strip().removeprefix("figures/")
        path = document.figure_paths().get(name)
        if path is None:
            count = len(document.figure_paths())
            raise UserError(
                f"This document has no figure with that name. It has {count} figure(s), and "
                "get_outline shows their names."
            )
        image, kind = _prepare_image(path, config)
        link = next((item for item in document.text.figures() if item.name == name), None)
        page = f"page {link.page}" if link is not None and link.page else "page unknown"
        return f"Figure of {page} of {describe_document(document)}.", image, kind

    def close(self) -> None:
        self._queue.close()
        self._setup.close()

    def _config(self) -> AppConfig:
        try:
            config = self._load_config()
            # Relative folders are refused here, with the other mistakes
            config.mcp.resolve_output_dir(config.paths)
            config.setup.resolve_folder()
            return config
        except (OSError, ValueError) as exc:
            raise UserError(
                "The settings of anypdf2md have an error and must be corrected first. "
                f"Technical detail: {str(exc)[:600]}"
            ) from exc

    @staticmethod
    def _library(config: AppConfig) -> DocumentLibrary:
        return DocumentLibrary(config.mcp.resolve_output_dir(config.paths))

    def _describe_active(self, job: Job) -> str:
        return f"{self._describe_job(job)}\n{_CONTINUES}"

    def _describe_job(self, job: Job) -> str:
        config = job.request.config
        lines = describe_job(
            job,
            jobs_before=self._queue.jobs_before(job),
            seconds_per_page=self._library(config).seconds_per_page(config.conversion.backend),
        )
        details = [f"file: {one_line(job.request.pdf_path.name)}"]
        detail = job.error.partition(TECHNICAL_DETAIL)[2]
        if detail:
            details.append(f"technical detail: {one_line(detail, 1500)}")
        return "\n".join(
            [
                *lines,
                f"document_id: {job.request.document_id}",
                details_block(details),
            ]
        )

    def _elsewhere(self, output_dir: Path, document_id: str) -> str | None:
        """Describe the conversion of this document by another application."""
        active = active_conversion(output_dir)
        if active is None or active.document_id != document_id:
            return None
        return f"{_describe_elsewhere(active)}\n{_CONTINUES}"

    @staticmethod
    def _describe_done(document: StoredDocument, first_line: str, notes: list[str]) -> str:
        warnings = all_warnings(document)
        return "\n".join(
            [
                first_line,
                *notes,
                describe_document(document),
                *document_notes(document),
                *warnings.statements,
                details_block([*name_lines(document), *warnings.details]),
                "Next: get_outline for the headings, search_document to find something, or "
                "read_pages.",
            ]
        )

    def _read(
        self,
        document: StoredDocument,
        start: int,
        end: int,
        start_at: int,
        tool: str,
        arguments: str,
        requested: tuple[int, int] | None = None,
        notes: Sequence[str] = (),
    ) -> str:
        """Return one part of a range of the text, with its pages and their warnings."""
        text = document.text
        if start_at:
            if not start <= start_at < end:
                raise UserError(
                    f"start_at={start_at} is outside this part. Use the value given by the "
                    "previous result, or leave it out to read from the beginning."
                )
            start = start_at
        stop = text.cut(start, end, self._config().mcp.max_result_chars)
        pages = text.pages_between(start, stop)
        if pages is not None and requested is not None:
            # Pages without text at the edges were also asked for
            first = pages[0] if start_at else requested[0]
            pages = (first, requested[1] if stop == end else pages[1])
        label = f"{pages[0]}-{pages[1]}" if pages else "unknown"
        warnings = warnings_for_pages(document, *(pages or (1, document.page_count)))
        lines = [
            f"Pages {label} of {describe_document(document)}",
            *notes,
            *document_notes(document),
            *warnings.statements,
            details_block([*name_lines(document), *warnings.details]),
        ]
        lines.append(document_block(text.render(start, stop), label))
        if stop < end:
            lines.append(
                f"CUT: this is not the end. Call {tool} with {arguments}, start_at={stop} to "
                "continue."
            )
        return "\n".join(lines)


def _conversion_config(config: AppConfig, document_type: DocumentType | None) -> AppConfig:
    """Pages must be known to be cited, and a tool must never send pages to an external LLM."""
    return ConversionOptions(
        mode=NoteMode.ARTICLE,
        document_type=document_type or config.mcp.document_type,
        page_markers=True,
        review=False,
    ).apply_to(config)


def _differences(document: StoredDocument, config: AppConfig) -> list[str]:
    saved = document.meta.get("settings")
    changed = changed_settings(saved, config.conversion)
    if not config.conversion.mineru_tier.strip() and "mineru_tier" in changed:
        # The tier was chosen by the models that were installed, not by a setting
        changed.remove("mineru_tier")
        if upgraded_tier(config, saved):
            changed.append("better models")
    if not changed and document.backend != config.conversion.backend:
        changed = ["backend"]
    if "backend" in changed and not is_present(config, config.conversion.backend):
        changed.remove("backend")  # Another conversion would use the same replacement
    if not changed:
        return []
    return [
        f"NOTE: it was made with other settings ({', '.join(changed)}). To convert it again with "
        "the current ones, call convert_pdf with reconvert=true."
    ]


def _describe_elsewhere(active: ActiveConversion) -> str:
    return "\n".join(
        [
            f"CONVERTING ({active.page_count or 'unknown number of'} pages), by another "
            "application on this computer.",
            f"document_id: {one_line(active.document_id)}",
            details_block([f"file: {one_line(active.file_name)}"]),
        ]
    )


def _more_warnings(document: StoredDocument, first: int) -> str:
    warnings = sorted_warnings(document)
    shown = warnings[first - 1 : first - 1 + _WARNINGS_PER_CALL]
    if not shown:
        raise UserError(f"This document has only {len(warnings)} warning(s).")
    last = first + len(shown) - 1
    lines = [
        f"Warnings {first}-{last} of {len(warnings)} of {describe_document(document)}",
        details_block(map(warning_line, shown)),
    ]
    if last < len(warnings):
        lines.append(f"There are more. Call check_conversion with first_warning={last + 1}.")
    return "\n".join(lines)


def _hit_line(document: StoredDocument, hit: SearchHit) -> str:
    where = page_label(document, hit.page)
    return f"[{where}{'' if hit.whole_word else ', part of a longer word'}] {hit.excerpt}"


def _prepare_image(path: Path, config: AppConfig, page: int | None = None) -> tuple[bytes, str]:
    child = ChildProcess(
        _IMAGE_MODULE,
        {
            "path": str(path),
            "page": page,
            "max_side": config.mcp.max_image_side,
            "max_bytes": config.mcp.max_image_kb * 1024,
        },
    )
    timer = threading.Timer(config.mcp.image_timeout_seconds, child.stop)
    timer.start()
    try:
        reply: Message = next(child.messages(), {})
    finally:
        timer.cancel()
        child.stop()
    if reply.get("type") != "image":
        detail = f" Technical detail: {str(reply['message'])[:300]}" if "message" in reply else ""
        raise UserError(
            "The image could not be prepared. Ask the user to open the PDF and look at that page."
            + detail
        )
    return base64.b64decode(reply["data"]), str(reply["format"])
