"""Queue of conversions: one at a time, in the background, with a state that can be asked for."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from anypdf2md.config.settings import AppConfig
from anypdf2md.mcp_server.child_process import ChildProcess, Message
from anypdf2md.mcp_server.errors import UserError

_WORKER_MODULE = "anypdf2md.mcp_server.conversion_worker"
_CRASHED = (
    "The conversion stopped unexpectedly, which usually means that the computer ran out of memory. "
    "Close other programs and try again. If it happens again, split the PDF into smaller files."
)


class JobState(StrEnum):
    QUEUED = "queued"
    STARTING = "starting"
    WAITING = "waiting"  # For a conversion of another application
    CONVERTING = "converting"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class ConversionRequest:
    document_id: str
    pdf_path: Path
    output_dir: Path
    config: AppConfig
    reconvert: bool = False
    # Another application can save the same document while this request waits for its turn
    requested_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


@dataclass(slots=True, eq=False)
class Job:
    request: ConversionRequest
    state: JobState = JobState.QUEUED
    page_count: int = 0
    notices: list[str] = field(default_factory=list)
    error: str = ""
    started_at: float | None = None

    @property
    def is_active(self) -> bool:
        return self.state not in {JobState.DONE, JobState.FAILED, JobState.CANCELLED}

    @property
    def elapsed_seconds(self) -> float:
        return time.monotonic() - self.started_at if self.started_at is not None else 0.0

    def update(self, message: Message) -> None:
        if not self.is_active:
            return
        match message.get("type"):
            case "pages":
                self.page_count = int(message["count"])
            case "notice":
                self.notices.append(str(message["text"]))
            case "waiting":
                self.state = JobState.WAITING
            case "converting":
                self.state = JobState.CONVERTING
                self.started_at = time.monotonic()
            case "failed":
                self.error = str(message["message"])
                self.state = JobState.FAILED
            case "done":
                self.state = JobState.DONE


class ConversionRunner(Protocol):
    """Runs one conversion and reports it with the messages that `Job.update` understands."""

    def run(self, request: ConversionRequest, on_message: Callable[[Message], None]) -> None: ...

    def cancel(self, request: ConversionRequest) -> None:
        """End this conversion, or never start it. Return when none of its programs runs."""
        ...

    def stop(self) -> None:
        """End the conversion in progress, if any, and refuse new ones. Called by other threads."""
        ...


class ProcessRunner:
    """Runs each conversion in its own process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._child: ChildProcess | None = None
        self._request: ConversionRequest | None = None
        self._cancelled: ConversionRequest | None = None
        self._stopped = False

    def run(self, request: ConversionRequest, on_message: Callable[[Message], None]) -> None:
        with self._lock:
            if self._stopped or self._cancelled is request:
                return
            self._request = request
            child = self._child = ChildProcess(
                _WORKER_MODULE,
                {
                    "pdf_path": str(request.pdf_path),
                    "output_dir": str(request.output_dir),
                    "config": request.config.model_dump(mode="json"),
                    "document_id": request.document_id,
                    "reconvert": request.reconvert,
                    "requested_at": request.requested_at,
                },
            )
        try:
            for message in child.messages():
                on_message(message)
        finally:
            child.stop()

    def cancel(self, request: ConversionRequest) -> None:
        with self._lock:
            self._cancelled = request
            child = self._child if self._request is request else None
        if child is not None:
            child.stop()

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            child = self._child
        if child is not None:
            child.stop()


class ConversionQueue:
    """Keeps one job per document, and the last result of each while the server is open."""

    def __init__(self, runner: ConversionRunner) -> None:
        self._runner = runner
        self._changed = threading.Condition()
        self._waiting: deque[Job] = deque()
        self._jobs: dict[str, Job] = {}
        self._closed = False
        self._thread: threading.Thread | None = None

    def submit(self, request: ConversionRequest, *, max_queued: int) -> Job:
        """Add a conversion, or return the active one of the same document."""
        with self._changed:
            current = self._jobs.get(request.document_id)
            if current is not None and current.is_active:
                return current
            if len(self._waiting) >= max_queued:
                raise UserError(
                    f"There are already {len(self._waiting)} PDFs waiting to be converted. Wait "
                    "for some of them to finish, then try again."
                )
            job = self._jobs[request.document_id] = Job(request)
            self._waiting.append(job)
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, daemon=True)
                self._thread.start()
            self._changed.notify()
            return job

    def cancel(self, document_id: str) -> bool:
        """Stop a conversion of this server. Return False when there is none to stop."""
        with self._changed:
            job = self._jobs.get(document_id.strip().lower())
            if job is None or not job.is_active:
                return False
            job.state = JobState.CANCELLED
            if job in self._waiting:
                self._waiting.remove(job)
                return True
        self._runner.cancel(job.request)
        return True

    def get(self, document_id: str) -> Job | None:
        with self._changed:
            return self._jobs.get(document_id.strip().lower())

    def active_jobs(self) -> list[Job]:
        with self._changed:
            return [job for job in self._jobs.values() if job.is_active]

    def jobs_before(self, job: Job) -> int:
        """Return how many conversions have to end before this one starts."""
        with self._changed:
            if job not in self._waiting:
                return 0
            running = sum(
                item.is_active and item not in self._waiting for item in self._jobs.values()
            )
            return self._waiting.index(job) + running

    def close(self) -> None:
        with self._changed:
            self._closed = True
            self._waiting.clear()
            self._changed.notify()
        self._runner.stop()

    def _work(self) -> None:
        while True:
            with self._changed:
                while not self._waiting and not self._closed:
                    self._changed.wait()
                if self._closed:
                    return
                job = self._waiting.popleft()
                job.state = JobState.STARTING
            self._run(job)

    def _run(self, job: Job) -> None:
        try:
            self._runner.run(job.request, job.update)
        except Exception as exc:
            if not job.is_active:
                return
            job.error = f"The conversion could not start. Technical detail: {exc}"
            job.state = JobState.FAILED
        if job.is_active:
            job.error = _CRASHED
            job.state = JobState.FAILED
