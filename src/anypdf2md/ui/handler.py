"""HTTP routes and request guards of the local Web UI."""

from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from anypdf2md.ui import desktop
from anypdf2md.ui.jobs import JobManager, JobRequest
from anypdf2md.ui.multipart import parse_multipart
from anypdf2md.ui.status import collect_llm_status, collect_status

_LOCAL_HOSTNAMES = ("127.0.0.1", "localhost", "[::1]")
# Not from the system: Windows may not know .webp, and its registry can change the others
_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}
_BASE_CSP = (
    "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
_APP_CSP = f"{_BASE_CSP}; script-src 'unsafe-inline'; connect-src 'self'"


class UiServer(ThreadingHTTPServer):
    """HTTP server carrying the state its request handlers need."""

    def __init__(self, address: tuple[str, int], jobs: JobManager, html_page: bytes) -> None:
        super().__init__(address, UiRequestHandler)
        self.jobs = jobs
        self.html_page = html_page


class UiRequestHandler(BaseHTTPRequestHandler):
    server: UiServer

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
        port = self.server.server_port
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
        limit_mb = self.server.jobs.load_config().ui.max_upload_mb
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
            self._send_bytes(
                self.server.html_page, content_type="text/html; charset=utf-8", csp=_APP_CSP
            )
            return

        if parsed.path == "/api/status":
            self._send_json(collect_status(self.server.jobs.load_config()))
            return

        if parsed.path == "/api/llm":
            self._send_json(collect_llm_status(self.server.jobs.load_config()))
            return

        if parsed.path.startswith("/api/jobs/"):
            job_id = parsed.path.removeprefix("/api/jobs/").strip("/")
            job = self.server.jobs.get_job(job_id)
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
        body = self._read_body()
        if body is None:
            return
        route = {
            "/api/pick-folder": self._handle_pick_folder,
            "/api/convert": self._handle_convert,
            "/api/open": self._handle_open,
        }.get(urlparse(self.path).path)
        if route is None:
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        route(body)

    @staticmethod
    def _parse_json(body: bytes) -> dict[str, Any] | None:
        try:
            data: Any = json.loads(body)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def _handle_pick_folder(self, body: bytes) -> None:
        request = self._parse_json(body) or {}
        self._send_json({"path": desktop.pick_folder(str(request.get("initial_dir") or ""))})

    def _handle_convert(self, body: bytes) -> None:
        files, fields = parse_multipart(self.headers.get("Content-Type", ""), body)
        if not files:
            self._send_json(
                {"error": "Selecione ou arraste pelo menos um arquivo PDF."},
                status=HTTPStatus.BAD_REQUEST,
            )
            return
        try:
            request = JobRequest.from_form(fields)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        job = self.server.jobs.create_job(uploaded_files=files, request=request)
        self._send_json({"job_id": job.job_id}, status=HTTPStatus.ACCEPTED)

    def _handle_open(self, body: bytes) -> None:
        request = self._parse_json(body)
        if request is None:
            self._send_json({"error": "Invalid JSON"}, status=HTTPStatus.BAD_REQUEST)
            return
        target = str(request.get("path") or "").strip()
        if not target or not self.server.jobs.is_allowed_path(target):
            self._send_json({"error": "Path not allowed"}, status=HTTPStatus.FORBIDDEN)
            return
        if not desktop.open_path(target, reveal=bool(request.get("reveal", False))):
            self._send_json(
                {"error": f"Não foi possível abrir. O arquivo está em: {target}"},
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return
        self._send_json({"ok": True})

    def _handle_html_preview(self, route: str) -> None:
        """Serve `<job>/<idx>/` and the relative `figures/<name>` files it references."""
        job_id, _, rest = route.partition("/")
        raw_idx, _, asset = rest.partition("/")
        job = self.server.jobs.get_job(job_id)
        idx = int(raw_idx) if raw_idx.isascii() and raw_idx.isdigit() else -1
        html_path = job.items[idx].html_path if job and 0 <= idx < len(job.items) else ""
        if html_path and not asset and Path(html_path).is_file():
            self._send_bytes(Path(html_path).read_bytes(), content_type="text/html; charset=utf-8")
            return

        if html_path and asset.startswith("figures/"):
            name = unquote(asset.removeprefix("figures/"))
            figures_dir = Path(html_path).parent / "figures"
            content_type = _IMAGE_TYPES.get(Path(name).suffix.lower())
            if content_type and figures_dir.is_dir():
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

        job = self.server.jobs.get_job(job_id)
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

        self._send_bytes(Path(target_str).read_bytes(), content_type="text/plain; charset=utf-8")
