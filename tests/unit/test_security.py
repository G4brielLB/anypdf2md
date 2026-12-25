"""Regression tests for privacy, untrusted PDF content, and local Web UI hardening."""

from __future__ import annotations

import http.client
import importlib.util
import json
import shlex
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from anypdf2md.backends.common import collect_and_rewrite_figures
from anypdf2md.config.settings import LlmConfig
from anypdf2md.domain.models import Document, Metadata
from anypdf2md.llm import LlmConnectionError, OpenAICompatibleClient
from anypdf2md.services.html_renderer import JinjaHtmlRenderer
from anypdf2md.services.html_sanitizer import sanitize_article_html
from anypdf2md.services.outcome import ConversionOutcome
from anypdf2md.ui import create_ui_server, desktop, jobs

Reply = tuple[int, dict[str, str], bytes]


def _serve(server: HTTPServer) -> None:
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()


# --- LLM client -----------------------------------------------------------------------------


class _RecordingHandler(BaseHTTPRequestHandler):
    reply = b'{"choices": [{"message": {"content": "ok"}}]}'
    hits: list[str]

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.hits.append(self.path)
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.reply)))
        self.end_headers()
        self.wfile.write(self.reply)


@pytest.fixture
def make_http_server() -> Iterator[Any]:
    servers: list[HTTPServer] = []

    def _make(reply: bytes = _RecordingHandler.reply) -> tuple[int, list[str]]:
        hits: list[str] = []
        handler = type("_Handler", (_RecordingHandler,), {"hits": hits, "reply": reply})
        server = HTTPServer(("127.0.0.1", 0), handler)
        servers.append(server)
        _serve(server)
        return server.server_address[1], hits

    yield _make
    for server in servers:
        server.shutdown()
        server.server_close()


def test_local_llm_request_never_goes_through_system_proxy(
    make_http_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    llm_port, llm_hits = make_http_server()
    proxy_port, proxy_hits = make_http_server()
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{proxy_port}")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)

    client = OpenAICompatibleClient(
        LlmConfig(base_url=f"http://localhost:{llm_port}/v1", model="m")
    )
    assert client.chat_vision(system_prompt="s", user_text="paper text") == "ok"
    assert llm_hits == ["/v1/chat/completions"]
    assert proxy_hits == []


def test_invalid_json_from_llm_is_a_recoverable_error(make_http_server: Any) -> None:
    port, _ = make_http_server(b"<html>not json</html>")
    client = OpenAICompatibleClient(LlmConfig(base_url=f"http://127.0.0.1:{port}/v1", model="m"))
    with pytest.raises(LlmConnectionError):
        client.chat_vision(system_prompt="s", user_text="t")


# --- Untrusted PDF content ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "forbidden"),
    [
        ("<script>alert(1)</script>", "alert(1)"),
        ("<img src=x onerror=alert(1)>", "onerror"),
        ('<a href="javascript:alert(1)">x</a>', "javascript:"),
        ('<a href="data:text/html,x">x</a>', "data:"),
        ("<iframe src='https://tracker.example'></iframe>", "iframe"),
        ("![t](https://tracker.example/p.png)", "tracker.example"),
        ('<img src="//tracker.example/p.png">', "tracker.example"),
        ('<img src="/\\tracker.example/p.png">', "tracker.example"),
        ('<img src="\t//tracker.example/p.png">', "tracker.example"),
        ('<img src="&#1;//tracker.example/p.png">', "tracker.example"),
        ('<a href="&#1;//tracker.example/p">x</a>', "tracker.example"),
        ('<a href="\\\\tracker.example\\p">x</a>', "tracker.example"),
        ('<img src="data:image/svg+xml;base64,AAAA">', "svg"),
    ],
)
def test_html_export_neutralizes_active_pdf_content(payload: str, forbidden: str) -> None:
    doc = Document(
        source_pdf=Path("x.pdf"),
        backend_name="mineru",
        markdown=f"Before\n\n{payload}\n\nAfter",
        metadata=Metadata(title="T"),
    )
    page = JinjaHtmlRenderer().render(doc, "k")
    assert "Content-Security-Policy" in page
    body = page.split('<main class="paper-body">')[1]
    assert forbidden not in body
    assert "Before" in body
    assert "After" in body


def test_sanitizer_keeps_local_and_embedded_raster_images() -> None:
    assert 'src="figures/a.png"' in sanitize_article_html('<img src="figures/a.png">')
    embedded = "data:image/png;base64,AAAA"
    assert embedded in sanitize_article_html(f'<img src="{embedded}">')


@pytest.mark.usefixtures("needs_symlinks")
def test_figures_are_only_collected_from_backend_output(tmp_path: Path) -> None:
    root = tmp_path / "out"
    (root / "images").mkdir(parents=True)
    (root / "images" / "ok.png").write_bytes(b"ok")
    (root / "notes.txt").write_bytes(b"not an image")
    outside = tmp_path / "private.png"
    outside.write_bytes(b"secret")
    (root / "link.png").symlink_to(outside)

    markdown = f"![a]({outside}) ![b](../private.png) ![c](link.png) ![d](notes.txt) ![e](ok.png)"
    rewritten, figures = collect_and_rewrite_figures(markdown, root, extract_figures=True)
    assert [f.image_bytes for f in figures] == [b"ok"]
    assert "![e](figures/fig_001.png)" in rewritten


# --- Web UI ---------------------------------------------------------------------------------


class _Ui:
    def __init__(self, config_path: Path) -> None:
        self.server = create_ui_server(port=0, config_path=config_path)
        self.port = self.server.server_address[1]
        self.state = self.server.jobs
        _serve(self.server)

    def request(
        self, method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None
    ) -> Reply:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body or None, headers or {})
        resp = conn.getresponse()
        return resp.status, dict(resp.getheaders()), resp.read()


@pytest.fixture
def ui(tmp_path: Path) -> Iterator[_Ui]:
    config = tmp_path / "ui.toml"
    config.write_text("[ui]\nmax_upload_mb = 1\n", encoding="utf-8")
    instance = _Ui(config)
    yield instance
    instance.server.shutdown()
    instance.server.server_close()


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.example"},
        {"Origin": "https://evil.example"},
        {"Origin": "http://localhost:1"},
        {"Origin": "null"},
    ],
)
@pytest.mark.parametrize("path", ["/api/convert", "/api/open", "/api/pick-folder"])
def test_ui_rejects_requests_from_other_sites(ui: _Ui, headers: dict[str, str], path: str) -> None:
    with (
        patch.object(ui.state, "create_job") as create_job,
        patch.object(desktop, "pick_folder") as pick_folder,
    ):
        assert ui.request("POST", path, b"{}", headers)[0] == 403
    create_job.assert_not_called()
    pick_folder.assert_not_called()


def test_ui_rejects_dns_rebinding_on_get_and_allows_its_own_page(ui: _Ui) -> None:
    assert ui.request("GET", "/", headers={"Host": f"evil.example:{ui.port}"})[0] == 403
    status, headers, _ = ui.request("GET", "/", headers={"Host": f"localhost:{ui.port}"})
    assert status == 200
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]

    own_origin = {"Origin": f"http://127.0.0.1:{ui.port}"}
    status, _, body = ui.request("POST", "/api/open", b'{"path": "/etc/passwd"}', own_origin)
    assert status == 403
    assert b"Path not allowed" in body


def test_ui_enforces_upload_limit_and_valid_length(ui: _Ui) -> None:
    too_big = {"Content-Length": str(2 * 1024 * 1024)}
    assert ui.request("POST", "/api/convert", headers=too_big)[0] == 413
    assert ui.request("POST", "/api/convert", headers={"Content-Length": "-1"})[0] == 400


def test_ui_preview_serves_html_and_figures_without_traversal(ui: _Ui, tmp_path: Path) -> None:
    figures = tmp_path / "k" / "figures"
    figures.mkdir(parents=True)
    (figures / "fig_001.png").write_bytes(b"png")
    (figures / "fig_002.webp").write_bytes(b"webp")
    (figures / "notes.txt").write_bytes(b"text")
    (tmp_path / "k" / "secret.png").write_bytes(b"secret")
    html = tmp_path / "k" / "k.html"
    html.write_text("<p>hi</p>", encoding="utf-8")
    item = ConversionOutcome(filename="x.pdf", html_path=str(html))
    ui.state._jobs["j"] = jobs.ConversionJob(job_id="j", items=[item])

    # Some Windows computers do not know .webp, the format that MinerU writes
    with patch("mimetypes.guess_type", return_value=(None, None)):
        status, headers, body = ui.request("GET", "/preview/j/0/figures/fig_002.webp")
    assert (status, headers["Content-Type"], body) == (200, "image/webp", b"webp")
    assert ui.request("GET", "/preview/j/0/figures/notes.txt")[0] == 404

    status, headers, body = ui.request("GET", "/preview/j/0/")
    assert (status, body) == (200, b"<p>hi</p>")
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert "script-src" not in headers["Content-Security-Policy"]
    assert ui.request("GET", "/preview/j/0/figures/fig_001.png")[2] == b"png"
    for bad in ("0/figures/../secret.png", "0/figures/..%2Fsecret.png", "1/", "x/", "0/k.html"):
        assert ui.request("GET", f"/preview/j/{bad}")[0] == 404


def test_ui_keeps_same_named_uploads_apart_and_never_symlinks_them(tmp_path: Path) -> None:
    seen: list[bytes] = []
    configs: list[Any] = []

    class _Pipeline:
        def run(self, pdf_path: Path, **_kwargs: object) -> None:
            seen.append(pdf_path.read_bytes())
            raise RuntimeError("stop")

    def _build(cfg: Any, **_kwargs: object) -> _Pipeline:
        configs.append(cfg)
        return _Pipeline()

    config = tmp_path / "c.toml"
    config.write_text("", encoding="utf-8")
    with (
        patch.object(jobs, "build_pipeline", side_effect=_build),
        patch("anypdf2md.ui.jobs.threading.Thread") as thread,
    ):
        job = jobs.JobManager(config).create_job(
            uploaded_files=[("paper.pdf", b"A"), ("Paper.pdf", b"B"), ("paper (2).pdf", b"C")],
            request=jobs.JobRequest.from_form(
                {"pdf_action": "symlink", "output_dir": str(tmp_path)}
            ),
        )
        call = thread.call_args.kwargs
        call["target"](*call["args"])
    assert seen == [b"A", b"B", b"C"]
    assert len({item.filename.casefold() for item in job.items}) == 3
    assert configs[0].conversion.pdf_action == "copy"


def test_ui_says_when_the_file_manager_cannot_open(ui: _Ui, tmp_path: Path) -> None:
    note = tmp_path / "note.md"
    note.write_text("x", encoding="utf-8")
    ui.state._jobs["j"] = jobs.ConversionJob(
        job_id="j", items=[ConversionOutcome(filename="x.pdf", note_path=str(note))]
    )
    body = json.dumps({"path": str(note), "reveal": True}).encode()
    with (
        patch.object(ui.state, "is_allowed_path", return_value=True),
        patch("anypdf2md.ui.desktop.subprocess.Popen", side_effect=FileNotFoundError),
    ):
        status, _, reply = ui.request("POST", "/api/open", body)
    assert status == 500
    assert "note.md" in json.loads(reply)["error"]


@pytest.mark.skipif(sys.platform == "win32", reason="the macOS picker needs a macOS folder name")
def test_folder_picker_passes_path_as_argument_not_as_script(tmp_path: Path) -> None:
    folder = tmp_path / 'a\\" & (do shell script "x") & "'
    folder.mkdir()
    with (
        patch("anypdf2md.ui.desktop.platform.system", return_value="Darwin"),
        patch("anypdf2md.ui.desktop.subprocess.run") as run,
    ):
        run.return_value.returncode = 0
        run.return_value.stdout = "/chosen/\n"
        assert desktop.pick_folder(str(folder)) == "/chosen"
    command = run.call_args.args[0]
    assert "do shell script" not in command[2]
    assert command[3] == str(folder.resolve())


@pytest.mark.skipif(sys.platform == "win32", reason="the launcher is only created on macOS")
def test_macos_launcher_quotes_project_path() -> None:
    script = Path(__file__).resolve().parents[2] / "scripts" / "create_macos_app.py"
    spec = importlib.util.spec_from_file_location("create_macos_app", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    project = Path("/nonexistent/My $(touch pwned) dir")
    launcher = module._build_launch_script(project, 8765)
    assert f"PROJECT_DIR={shlex.quote(str(project))}\n" in launcher
    assert "/tmp/" not in launcher
