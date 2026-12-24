"""Local-only threaded HTTP server powering the anypdf2md drag-and-drop Web UI."""

from __future__ import annotations

import json
import mimetypes
import os
import platform
import shutil
import subprocess
import tempfile
import threading
import uuid
import webbrowser
from dataclasses import dataclass, field
from email.parser import BytesParser
from email.policy import default as email_default_policy
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlparse

from anypdf2md.backends.registry import create_default_registry
from anypdf2md.config.settings import AppConfig, NoteMode, PdfAction, load_config
from anypdf2md.domain.models import IssueSeverity
from anypdf2md.llm import LlmConnectionError, LocalOpenAIClient, PrivacyViolationError
from anypdf2md.services.factory import build_pipeline

_LOCAL_HOSTNAMES = ("127.0.0.1", "localhost", "[::1]")
_BASE_CSP = (
    "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
_APP_CSP = f"{_BASE_CSP}; script-src 'unsafe-inline'; connect-src 'self'"


@dataclass
class _JobItemResult:
    filename: str
    status: str = "pending"
    citekey: str = ""
    backend: str = ""
    pages: int = 0
    tables: int = 0
    figures: int = 0
    errors: int = 0
    warnings: int = 0
    review_edits: int = 0
    elapsed_seconds: float = 0.0
    output_dir: str = ""
    note_path: str = ""
    html_path: str = ""
    report_path: str = ""
    error_message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "status": self.status,
            "citekey": self.citekey,
            "backend": self.backend,
            "pages": self.pages,
            "tables": self.tables,
            "figures": self.figures,
            "errors": self.errors,
            "warnings": self.warnings,
            "review_edits": self.review_edits,
            "elapsed_seconds": round(self.elapsed_seconds, 2),
            "output_dir": self.output_dir,
            "note_path": self.note_path,
            "html_path": self.html_path,
            "report_path": self.report_path,
            "error_message": self.error_message,
        }


@dataclass
class _ConversionJob:
    job_id: str
    status: str = "running"
    logs: list[str] = field(default_factory=list)
    items: list[_JobItemResult] = field(default_factory=list)
    temp_dir: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "status": self.status,
            "logs": list(self.logs),
            "items": [item.to_dict() for item in self.items],
        }


class _UiState:
    """Thread-safe state shared across HTTP handler instances."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path
        self._lock = threading.Lock()
        self._jobs: dict[str, _ConversionJob] = {}
        self._allowed_open_paths: set[str] = set()

    def load_active_config(self) -> AppConfig:
        return load_config(self.config_path)

    def create_job(
        self,
        *,
        uploaded_files: list[tuple[str, bytes]],
        options: dict[str, Any],
    ) -> _ConversionJob:
        job_id = uuid.uuid4().hex[:12]
        temp_dir = Path(tempfile.mkdtemp(prefix=f"anypdf2md_ui_{job_id}_"))
        saved_paths: list[tuple[str, Path]] = []
        items: list[_JobItemResult] = []

        used_names: set[str] = set()
        for raw_name, payload in uploaded_files:
            safe_name = Path(raw_name).name or f"paper_{len(saved_paths) + 1}.pdf"
            if not safe_name.lower().endswith(".pdf"):
                safe_name += ".pdf"
            stem = Path(safe_name).stem
            copy_number = 2
            while safe_name.casefold() in used_names:
                safe_name = f"{stem} ({copy_number}).pdf"
                copy_number += 1
            used_names.add(safe_name.casefold())
            dest = temp_dir / safe_name
            dest.write_bytes(payload)
            saved_paths.append((safe_name, dest))
            items.append(_JobItemResult(filename=safe_name))

        job = _ConversionJob(job_id=job_id, status="running", items=items, temp_dir=temp_dir)
        with self._lock:
            self._jobs[job_id] = job

        worker = threading.Thread(
            target=self._run_job,
            args=(job, saved_paths, options),
            daemon=True,
        )
        worker.start()
        return job

    def get_job(self, job_id: str) -> _ConversionJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def is_allowed_path(self, target: str) -> bool:
        resolved = str(Path(target).expanduser().resolve())
        with self._lock:
            return resolved in self._allowed_open_paths

    def _register_allowed_paths(self, *paths: Path | None) -> None:
        with self._lock:
            for p in paths:
                if p is not None:
                    self._allowed_open_paths.add(str(p.resolve()))

    def _log(self, job: _ConversionJob, message: str) -> None:
        with self._lock:
            job.logs.append(message)

    def _run_job(
        self,
        job: _ConversionJob,
        saved_paths: list[tuple[str, Path]],
        options: dict[str, Any],
    ) -> None:
        try:
            cfg = self.load_active_config()
            reading_mode = bool(options.get("reading_mode", False))
            mode = NoteMode.READING if reading_mode else NoteMode.ARTICLE
            backend = str(options.get("backend") or cfg.conversion.backend)
            export_html = bool(options.get("export_html", cfg.conversion.export_html))
            review = bool(options.get("review", False))
            fetch_doi = bool(options.get("fetch_doi", cfg.metadata.fetch_doi))
            compress_pdf = bool(options.get("compress_pdf", cfg.conversion.compress_pdf))
            pdf_action_raw = str(options.get("pdf_action") or cfg.conversion.pdf_action.value)
            llm_model = str(options.get("llm_model") or "").strip()
            output_dir_raw = str(options.get("output_dir") or "").strip()

            pdf_action = PdfAction(pdf_action_raw)
            if pdf_action == PdfAction.SYMLINK:
                # Uploads live in a temporary folder, so a symlink would break after the job
                pdf_action = PdfAction.COPY
                self._log(job, "Symlink is unavailable for uploaded PDFs; copying instead.")
            cfg.conversion.pdf_action = pdf_action
            cfg.conversion.compress_pdf = compress_pdf
            cfg.conversion.export_html = export_html
            cfg.metadata.fetch_doi = fetch_doi
            cfg.llm.enabled = review
            if llm_model:
                cfg.llm.model = llm_model

            output_root = (
                Path(output_dir_raw).expanduser()
                if output_dir_raw
                else cfg.paths.resolve_output_root(reading_mode=reading_mode)
            )
            self._log(
                job,
                f"Starting batch ({len(saved_paths)} file(s)) | mode={mode.value} | "
                f"backend={backend} | output={output_root}",
            )

            pipeline = build_pipeline(
                cfg,
                backend_override=backend,
                mode=mode,
                on_progress=lambda msg: self._log(job, f"  {msg}"),
            )

            total = len(saved_paths)
            any_error = False
            for idx, (display_name, pdf_path) in enumerate(saved_paths):
                item = job.items[idx]
                item.status = "running"
                self._log(job, f"[{idx + 1}/{total}] Converting {display_name}...")
                try:
                    result = pipeline.run(
                        pdf_path,
                        output_root=output_root,
                        review=review,
                        export_html=export_html,
                    )
                    self._register_allowed_paths(
                        result.output_dir,
                        result.note_path,
                        result.html_path,
                        result.report_path,
                        result.pdf_path,
                    )
                    item.status = "done"
                    item.citekey = result.citekey
                    item.backend = result.document.backend_name
                    item.pages = result.document.page_count
                    item.tables = len(result.document.tables)
                    item.figures = len(result.document.figures)
                    item.errors = sum(1 for i in result.issues if i.severity == IssueSeverity.ERROR)
                    item.warnings = sum(
                        1 for i in result.issues if i.severity == IssueSeverity.WARNING
                    )
                    item.review_edits = len(result.review_edits)
                    item.elapsed_seconds = result.document.elapsed_seconds
                    item.output_dir = str(result.output_dir)
                    item.note_path = str(result.note_path)
                    item.html_path = str(result.html_path) if result.html_path else ""
                    item.report_path = str(result.report_path)
                    self._log(
                        job,
                        f"[{idx + 1}/{total}] Done: {result.citekey} -> {result.output_dir} "
                        f"({result.document.elapsed_seconds:.1f}s)",
                    )
                except Exception as exc:
                    any_error = True
                    item.status = "error"
                    item.error_message = str(exc)
                    self._log(job, f"[{idx + 1}/{total}] Error on {display_name}: {exc}")

            job.status = "completed_with_errors" if any_error else "done"
        except Exception as exc:
            job.status = "error"
            self._log(job, f"Fatal error: {exc}")
        finally:
            if job.temp_dir is not None:
                shutil.rmtree(job.temp_dir, ignore_errors=True)


def _parse_multipart(
    content_type: str, body: bytes
) -> tuple[list[tuple[str, bytes]], dict[str, str]]:
    """Parse multipart/form-data using Python stdlib email parser (no deprecated cgi module)."""
    header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode()
    msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + body)
    files: list[tuple[str, bytes]] = []
    fields: dict[str, str] = {}

    if not msg.is_multipart():
        return files, fields

    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        filename = part.get_filename()
        raw_payload = part.get_payload(decode=True)
        payload = raw_payload if isinstance(raw_payload, bytes) else b""
        if filename:
            files.append((filename, payload))
        else:
            fields[str(name)] = payload.decode("utf-8", errors="replace")

    return files, fields


def _pick_folder_macos(initial_dir: str = "") -> str:
    """Open native macOS Finder folder chooser dialog via AppleScript."""
    if platform.system() != "Darwin":
        return ""
    prompt = "Escolha a pasta de saída para os artigos convertidos"
    chooser = f'choose folder with prompt "{prompt}"'
    arguments: list[str] = []
    if initial_dir and Path(initial_dir).expanduser().is_dir():
        # Passed as argv, never interpolated into the script source
        arguments = [str(Path(initial_dir).expanduser().resolve())]
        chooser += " default location (POSIX file (item 1 of argv))"
    script = f"on run argv\nreturn POSIX path of ({chooser})\nend run"
    proc = subprocess.run(
        ["osascript", "-e", script, *arguments],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip().rstrip("/")


def _collect_status(state: _UiState) -> dict[str, Any]:
    cfg = state.load_active_config()
    registry = create_default_registry()
    backends = []
    for name in registry.list_names():
        inst = registry.get(name, cfg.conversion)
        backends.append({"name": name, "available": inst.is_available()})

    lm_status: dict[str, Any] = {
        "reachable": False,
        "base_url": cfg.llm.base_url,
        "loaded_models": [],
        "available_models": [],
        "selected_model": "",
        "error": "",
    }
    try:
        client = LocalOpenAIClient(cfg.llm)
        client.ensure_privacy()
        v0_models = client.list_lmstudio_models()
        loaded = [str(m["id"]) for m in v0_models if m.get("state") == "loaded"]
        available = [
            {
                "id": str(m["id"]),
                "state": str(m.get("state") or "unknown"),
                "type": str(m.get("type") or "llm"),
            }
            for m in v0_models
            if m.get("type") != "embeddings"
        ]
        selected = client.resolve_model()
        lm_status.update(
            {
                "reachable": True,
                "loaded_models": loaded,
                "available_models": available,
                "selected_model": selected,
            }
        )
    except (PrivacyViolationError, LlmConnectionError) as exc:
        lm_status["error"] = str(exc)

    return {
        "default_output_dir": str(cfg.paths.resolve_output_root(reading_mode=False)),
        "reading_output_dir": str(cfg.paths.resolve_output_root(reading_mode=True)),
        "vault_configured": bool(cfg.paths.vault_path.strip()),
        "defaults": {
            "backend": cfg.conversion.backend,
            "reading_mode": cfg.conversion.default_mode == NoteMode.READING,
            "export_html": cfg.conversion.export_html,
            "review": cfg.llm.enabled,
            "fetch_doi": cfg.metadata.fetch_doi,
            "pdf_action": cfg.conversion.pdf_action.value,
            "compress_pdf": cfg.conversion.compress_pdf,
            "llm_model": cfg.llm.model,
        },
        "backends": backends,
        "lm_studio": lm_status,
        "is_macos": platform.system() == "Darwin",
    }


def _make_handler(state: _UiState, html_page: bytes) -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            # Silence verbose default stderr access logs
            return

        def _send_security_headers(self, csp: str) -> None:
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", csp)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")

        def _reject_foreign_request(self) -> bool:
            """Block DNS rebinding (Host) and cross-site requests (Origin) from web pages."""
            port = cast(ThreadingHTTPServer, self.server).server_port
            hosts = {f"{name}:{port}" for name in _LOCAL_HOSTNAMES}
            if port == 80:
                hosts.update(_LOCAL_HOSTNAMES)
            host = self.headers.get("Host", "").lower()
            origin = self.headers.get("Origin")
            if host in hosts and (origin is None or origin.lower() == f"http://{host}"):
                return False
            self._send_json({"error": "Forbidden"}, status=HTTPStatus.FORBIDDEN)
            return True

        def _read_body(self) -> bytes | None:
            """Read the request body, replying with an error when its size is not acceptable."""
            raw_length = self.headers.get("Content-Length", "0")
            if not (raw_length.isascii() and raw_length.isdigit()):
                self._send_json({"error": "Invalid Content-Length"}, status=HTTPStatus.BAD_REQUEST)
                return None
            limit_mb = state.load_active_config().ui.max_upload_mb
            if int(raw_length) > limit_mb * 1024 * 1024:
                self._send_json(
                    {"error": f"O envio excede o limite de {limit_mb} MB."},
                    status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                )
                return None
            return self.rfile.read(int(raw_length))

        def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self._send_security_headers(_BASE_CSP)
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(
            self,
            payload: bytes,
            *,
            content_type: str,
            status: int = HTTPStatus.OK,
            csp: str = _BASE_CSP,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self._send_security_headers(csp)
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            if self._reject_foreign_request():
                return
            parsed = urlparse(self.path)
            if parsed.path == "/":
                self._send_bytes(html_page, content_type="text/html; charset=utf-8", csp=_APP_CSP)
                return

            if parsed.path == "/api/status":
                self._send_json(_collect_status(state))
                return

            if parsed.path.startswith("/api/jobs/"):
                job_id = parsed.path.removeprefix("/api/jobs/").strip("/")
                job = state.get_job(job_id)
                if job is None:
                    self._send_json({"error": "Job not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                self._send_json(job.to_dict())
                return

            if parsed.path.startswith("/preview/"):
                self._handle_html_preview(parsed.path.removeprefix("/preview/"))
                return

            if parsed.path == "/api/file":
                self._handle_preview_file(parse_qs(parsed.query))
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            if self._reject_foreign_request():
                return
            parsed = urlparse(self.path)
            body = self._read_body()
            if body is None:
                return

            if parsed.path == "/api/pick-folder":
                try:
                    req = json.loads(body.decode("utf-8")) if body else {}
                except json.JSONDecodeError:
                    req = {}
                chosen = _pick_folder_macos(str(req.get("initial_dir") or ""))
                self._send_json({"path": chosen})
                return

            if parsed.path == "/api/convert":
                content_type = self.headers.get("Content-Type", "")
                files, fields = _parse_multipart(content_type, body)
                if not files:
                    self._send_json(
                        {"error": "Selecione ou arraste pelo menos um arquivo PDF."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return

                options: dict[str, Any] = {
                    "reading_mode": fields.get("reading_mode", "false").lower() == "true",
                    "output_dir": fields.get("output_dir", ""),
                    "backend": fields.get("backend", ""),
                    "export_html": fields.get("export_html", "false").lower() == "true",
                    "review": fields.get("review", "false").lower() == "true",
                    "fetch_doi": fields.get("fetch_doi", "true").lower() == "true",
                    "pdf_action": fields.get("pdf_action", "copy"),
                    "compress_pdf": fields.get("compress_pdf", "true").lower() == "true",
                    "llm_model": fields.get("llm_model", ""),
                }
                job = state.create_job(uploaded_files=files, options=options)
                self._send_json({"job_id": job.job_id}, status=HTTPStatus.ACCEPTED)
                return

            if parsed.path == "/api/open":
                try:
                    req = json.loads(body.decode("utf-8")) if body else {}
                except json.JSONDecodeError:
                    self._send_json({"error": "Invalid JSON"}, status=HTTPStatus.BAD_REQUEST)
                    return
                target = str(req.get("path") or "").strip()
                reveal = bool(req.get("reveal", False))
                if not target or not state.is_allowed_path(target):
                    self._send_json({"error": "Path not allowed"}, status=HTTPStatus.FORBIDDEN)
                    return
                if platform.system() == "Darwin":
                    cmd = ["open", "-R", target] if reveal else ["open", target]
                    subprocess.Popen(cmd)
                self._send_json({"ok": True})
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

        def _handle_html_preview(self, route: str) -> None:
            """Serve `<job>/<idx>/` and the relative `figures/<name>` files it references."""
            job_id, _, rest = route.partition("/")
            raw_idx, _, asset = rest.partition("/")
            job = state.get_job(job_id)
            idx = int(raw_idx) if raw_idx.isascii() and raw_idx.isdigit() else -1
            html_path = job.items[idx].html_path if job and 0 <= idx < len(job.items) else ""
            if html_path and not asset and Path(html_path).is_file():
                self._send_bytes(
                    Path(html_path).read_bytes(), content_type="text/html; charset=utf-8"
                )
                return

            if html_path and asset.startswith("figures/"):
                name = unquote(asset.removeprefix("figures/"))
                figures_dir = Path(html_path).parent / "figures"
                content_type = mimetypes.guess_type(name)[0] or ""
                if content_type.startswith("image/") and figures_dir.is_dir():
                    # Matching against the listing rules out any path traversal
                    for figure in figures_dir.iterdir():
                        if figure.name == name and figure.is_file():
                            self._send_bytes(figure.read_bytes(), content_type=content_type)
                            return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

        def _handle_preview_file(self, query: dict[str, list[str]]) -> None:
            job_id = (query.get("job_id") or [""])[0]
            kind = (query.get("kind") or ["report"])[0]
            try:
                idx = int((query.get("idx") or ["0"])[0])
            except ValueError:
                self._send_json({"error": "Invalid index"}, status=HTTPStatus.BAD_REQUEST)
                return

            job = state.get_job(job_id)
            if job is None or idx < 0 or idx >= len(job.items):
                self._send_json({"error": "Result not found"}, status=HTTPStatus.NOT_FOUND)
                return

            item = job.items[idx]
            target_str = {
                "report": item.report_path,
                "md": item.note_path,
            }.get(kind, "")
            if not target_str or not Path(target_str).is_file():
                self._send_json({"error": "File not generated"}, status=HTTPStatus.NOT_FOUND)
                return

            self._send_bytes(
                Path(target_str).read_bytes(), content_type="text/plain; charset=utf-8"
            )

    return _Handler


def create_ui_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    config_path: Path | None = None,
) -> ThreadingHTTPServer:
    """Create a local-only ThreadingHTTPServer bound strictly to localhost."""
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise PrivacyViolationError(
            f"Refusing to bind anypdf2md UI to non-local interface '{host}'."
        )

    html_path = Path(__file__).resolve().parent / "index.html"
    html_bytes = html_path.read_bytes()
    state = _UiState(config_path=config_path)
    handler = _make_handler(state, html_bytes)
    return ThreadingHTTPServer((host, port), handler)


def run_ui_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    config_path: Path | None = None,
    open_browser: bool = True,
) -> None:
    """Start the local Web UI server and open it in the default browser."""
    # Ensure local tool paths (e.g. ~/.local/bin for mineru-kit) are discoverable from .app launches
    home_local_bin = str(Path.home() / ".local" / "bin")
    brew_bin = "/opt/homebrew/bin"
    current_path = os.environ.get("PATH", "")
    extras = [p for p in (home_local_bin, brew_bin) if p not in current_path.split(":")]
    if extras:
        os.environ["PATH"] = ":".join([*extras, current_path])

    server = create_ui_server(host=host, port=port, config_path=config_path)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
