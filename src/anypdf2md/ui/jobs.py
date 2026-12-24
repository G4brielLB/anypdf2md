"""Runs uploaded PDFs in background threads and keeps their progress."""

from __future__ import annotations

import shutil
import tempfile
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any

from anypdf2md.config.settings import AppConfig, DocumentType, NoteMode, PdfAction, load_config
from anypdf2md.services.factory import build_pipeline
from anypdf2md.services.options import ConversionOptions
from anypdf2md.services.outcome import ConversionOutcome


@dataclass(frozen=True, slots=True)
class JobRequest:
    """Choices submitted by the Web UI form."""

    options: ConversionOptions = field(default_factory=ConversionOptions)
    output_dir: str = ""

    @classmethod
    def from_form(cls, fields: Mapping[str, str]) -> JobRequest:
        def _flag(name: str) -> bool | None:
            return fields[name].lower() == "true" if name in fields else None

        reading = _flag("reading_mode")
        mode = None if reading is None else NoteMode.READING if reading else NoteMode.ARTICLE
        pdf_action = fields.get("pdf_action", "")
        document_type = fields.get("document_type", "")
        return cls(
            options=ConversionOptions(
                backend=fields.get("backend") or None,
                mode=mode,
                document_type=DocumentType(document_type) if document_type else None,
                pdf_action=PdfAction(pdf_action) if pdf_action else None,
                compress_pdf=_flag("compress_pdf"),
                export_html=_flag("export_html"),
                fetch_doi=_flag("fetch_doi"),
                review=_flag("review"),
                llm_model=fields.get("llm_model", "").strip() or None,
            ),
            output_dir=fields.get("output_dir", "").strip(),
        )


@dataclass
class ConversionJob:
    """One submitted batch."""

    job_id: str
    items: list[ConversionOutcome] = field(default_factory=list)
    status: str = "running"
    logs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "status": self.status,
            "logs": list(self.logs),
            "items": [item.to_dict() for item in self.items],
        }


class JobManager:
    """Thread-safe job state shared across HTTP handler instances."""

    def __init__(self, config_path: Path | None = None) -> None:
        self._config_path = config_path
        self._lock = threading.Lock()
        self._jobs: dict[str, ConversionJob] = {}
        self._allowed_open_paths: set[str] = set()

    def load_config(self) -> AppConfig:
        return load_config(self._config_path)

    def create_job(
        self,
        *,
        uploaded_files: list[tuple[str, bytes]],
        request: JobRequest,
    ) -> ConversionJob:
        job_id = uuid.uuid4().hex[:12]
        upload_dir = Path(tempfile.mkdtemp(prefix=f"anypdf2md_ui_{job_id}_"))
        job = ConversionJob(job_id=job_id, items=self._save_uploads(uploaded_files, upload_dir))
        with self._lock:
            self._jobs[job_id] = job

        threading.Thread(target=self._run_job, args=(job, upload_dir, request), daemon=True).start()
        return job

    def get_job(self, job_id: str) -> ConversionJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def is_allowed_path(self, target: str) -> bool:
        resolved = str(Path(target).expanduser().resolve())
        with self._lock:
            return resolved in self._allowed_open_paths

    @staticmethod
    def _save_uploads(
        uploaded_files: list[tuple[str, bytes]], upload_dir: Path
    ) -> list[ConversionOutcome]:
        items: list[ConversionOutcome] = []
        used_names: set[str] = set()
        for raw_name, payload in uploaded_files:
            safe_name = Path(raw_name).name or f"paper_{len(items) + 1}.pdf"
            if not safe_name.lower().endswith(".pdf"):
                safe_name += ".pdf"
            stem = Path(safe_name).stem
            copy_number = 2
            while safe_name.casefold() in used_names:
                safe_name = f"{stem} ({copy_number}).pdf"
                copy_number += 1
            used_names.add(safe_name.casefold())
            saved = upload_dir / safe_name
            saved.write_bytes(payload)
            items.append(ConversionOutcome(filename=safe_name, source_pdf=str(saved)))
        return items

    def _allow_opening(self, item: ConversionOutcome) -> None:
        paths = (item.output_dir, item.note_path, item.html_path, item.report_path, item.pdf_path)
        with self._lock:
            self._allowed_open_paths.update(str(Path(p).resolve()) for p in paths if p)

    def _log(self, job: ConversionJob, message: str) -> None:
        with self._lock:
            job.logs.append(message)

    def _run_job(self, job: ConversionJob, upload_dir: Path, request: JobRequest) -> None:
        try:
            job.status = self._convert_all(job, request)
        except Exception as exc:
            self._log(job, f"Fatal error: {exc}")
            job.status = "error"
        finally:
            shutil.rmtree(upload_dir, ignore_errors=True)

    def _convert_all(self, job: ConversionJob, request: JobRequest) -> str:
        options = request.options
        config = self.load_config()
        if (options.pdf_action or config.conversion.pdf_action) == PdfAction.SYMLINK:
            # Uploads live in a temporary folder, so a symlink would break after the job
            options = replace(options, pdf_action=PdfAction.COPY)
            self._log(job, "Symlink is unavailable for uploaded PDFs; copying instead.")
        config = options.apply_to(config)

        mode = config.conversion.default_mode
        output_root = (
            Path(request.output_dir).expanduser()
            if request.output_dir
            else config.paths.resolve_output_root(reading_mode=mode == NoteMode.READING)
        )
        self._log(
            job,
            f"Starting batch ({len(job.items)} file(s)) | mode={mode.value} | "
            f"backend={config.conversion.backend} | output={output_root}",
        )
        pipeline = build_pipeline(config, on_progress=lambda msg: self._log(job, f"  {msg}"))

        total = len(job.items)
        for number, item in enumerate(job.items, start=1):
            self._log(job, f"[{number}/{total}] Converting {item.filename}...")
            result = item.record(
                partial(
                    pipeline.run,
                    Path(item.source_pdf),
                    output_root=output_root,
                    review=config.llm.enabled,
                    export_html=config.conversion.export_html,
                )
            )
            if result is None:
                self._log(job, f"[{number}/{total}] Error on {item.filename}: {item.error_message}")
                continue
            self._allow_opening(item)
            self._log(
                job,
                f"[{number}/{total}] Done: {item.citekey} -> {item.output_dir} "
                f"({item.elapsed_seconds:.1f}s)",
            )
        failed = any(item.error_message for item in job.items)
        return "completed_with_errors" if failed else "done"
