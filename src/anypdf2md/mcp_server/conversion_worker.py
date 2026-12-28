"""Converts one PDF in its own process: `python -m anypdf2md.mcp_server.conversion_worker`."""

from __future__ import annotations

import logging
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from pypdf import PdfReader

from anypdf2md.backends.registry import BackendNotAvailableError
from anypdf2md.config.settings import AppConfig
from anypdf2md.mcp_server.active_conversion import (
    LOCK_NAME,
    ActiveConversion,
    forget_conversion,
    published,
)
from anypdf2md.mcp_server.child_process import Message, connect_to_parent, parent_left
from anypdf2md.mcp_server.engine import prepare_conversion
from anypdf2md.mcp_server.errors import UserError
from anypdf2md.mcp_server.file_lock import try_lock
from anypdf2md.mcp_server.library import DocumentLibrary, document_id_of
from anypdf2md.plugins import PluginError
from anypdf2md.services.factory import build_pipeline
from anypdf2md.services.file_hash import SourceChangedError, sha256_of_file
from anypdf2md.services.writer import TEMPORARY_PREFIX

_UNFINISHED_SECONDS = 3600
_LOCK_INTERVAL_SECONDS = 1.0
_DETAIL_MAX_CHARS = 600


def main() -> None:
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    request, send = connect_to_parent()
    try:
        _convert(request, send)
    except Exception as exc:
        send({"type": "failed", "message": explain(exc)})
    else:
        send({"type": "done"})


def _convert(request: Message, send: Callable[[Message], None]) -> None:
    pdf_path, output_dir = Path(request["pdf_path"]), Path(request["output_dir"])
    document_id = str(request["document_id"])
    if document_id_of(sha256_of_file(pdf_path)) != document_id:
        raise SourceChangedError(f"{pdf_path.name} is not the same file anymore.")
    config = AppConfig.model_validate(request["config"])
    page_count = _count_pages(pdf_path)
    send({"type": "pages", "count": page_count})
    output_dir.mkdir(parents=True, exist_ok=True)
    with _only_conversion(output_dir / LOCK_NAME, lambda: send({"type": "waiting"})):
        existing = DocumentLibrary(output_dir).find(document_id)
        if existing is not None and (
            not request["reconvert"] or existing.is_newer_than(request["requested_at"])
        ):
            return  # Another application converted it while this one waited
        _remove_unfinished(output_dir)
        for note in prepare_conversion(config):
            send({"type": "notice", "text": note})
        pipeline = build_pipeline(
            config,
            on_progress=lambda text: send({"type": "notice", "text": text}),
            keep_every_pdf=True,
            before_write=_refuse_if_stopped,
        )
        send({"type": "converting"})
        with published(output_dir, ActiveConversion(document_id, pdf_path.name, page_count)):
            pipeline.run(
                pdf_path,
                output_root=output_dir,
                review=False,
                export_html=config.conversion.export_html,
            )


def _refuse_if_stopped() -> None:
    """A converter that was killed can look like one that finished, with part of the text."""
    if parent_left.is_set():
        raise InterruptedError("The conversion was stopped.")


def _remove_unfinished(output_dir: Path) -> None:
    """Delete what a killed conversion left. The command line can be writing a new one now."""
    forget_conversion(output_dir)
    for folder in output_dir.glob(f"{TEMPORARY_PREFIX}*"):
        with suppress(OSError):
            if folder.is_dir() and time.time() - folder.stat().st_mtime > _UNFINISHED_SECONDS:
                shutil.rmtree(folder, ignore_errors=True)


def _count_pages(pdf_path: Path) -> int:
    """Return zero when it is unknown: the converter may still open a file that pypdf cannot."""
    try:
        reader = PdfReader(pdf_path)
        locked = reader.is_encrypted and not reader.decrypt("")
        if not locked:
            return len(reader.pages)
    except Exception:
        return 0
    raise UserError(
        "This PDF is protected by a password. Ask the user to open it, save or print a copy "
        "without the password, and convert the copy."
    )


@contextmanager
def _only_conversion(lock_path: Path, on_wait: Callable[[], None]) -> Iterator[None]:
    """Wait for conversions of other servers: two applications can be open at the same time.

    The system releases the lock when the process ends, even after a crash.
    """
    with lock_path.open("ab") as file:
        waiting = False
        while not try_lock(file):
            if not waiting:
                on_wait()
            waiting = True
            time.sleep(_LOCK_INTERVAL_SECONDS)
        yield


def explain(error: Exception) -> str:
    """Say what to do about an error, with the technical cause for whoever gives support."""
    detail = f" Technical detail: {str(error)[:_DETAIL_MAX_CHARS] or type(error).__name__}"
    match error:
        case UserError():
            return str(error)
        case BackendNotAvailableError():
            return (
                "The program that reads the PDFs is not installed on this computer, or was not "
                f"found. get_status tells what is missing.{detail}"
            )
        case SourceChangedError():
            return (
                "The PDF was changed or replaced during the conversion, so the result was thrown "
                "away. Wait until the file is complete and call convert_pdf again."
            )
        case PluginError():
            return f"An extension listed in the configuration could not be loaded.{detail}"
        case subprocess.TimeoutExpired() | TimeoutError():
            return (
                "The conversion took longer than the time limit and was stopped. Close other "
                "programs and try again, split the PDF into smaller files, or raise "
                f"conversion.backend_timeout_seconds in the configuration file.{detail}"
            )
        case MemoryError():
            return "This computer ran out of memory. Close other programs and try again."
        case PermissionError():
            return (
                "A file or folder could not be written. Close the document if it is open in "
                "another program, check the permissions of the output folder, and try again."
                f"{detail}"
            )
        case OSError():
            return (
                "A file could not be read or written. Check the free disk space and that the PDF "
                f"is still in the same place, then try again.{detail}"
            )
    return (
        "The PDF could not be converted. Check that it opens normally in a PDF reader, close other "
        f"programs to free memory, and try once more.{detail}"
    )


if __name__ == "__main__":
    main()
