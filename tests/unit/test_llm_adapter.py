"""Tests for the OpenAI-compatible adapter: discovery, opt-in external APIs, and API keys."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.error import URLError

import pytest

from anypdf2md.config.settings import AppConfig, LlmConfig, load_config
from anypdf2md.domain.models import Document, Metadata
from anypdf2md.llm import (
    LlmConnectionError,
    ModelInfo,
    OpenAICompatibleClient,
    PrivacyViolationError,
    SelectiveVisionLlmReviewer,
)
from anypdf2md.services.factory import build_pipeline
from anypdf2md.ui.status import collect_llm_status

Responder = Callable[[str, dict[str, Any]], tuple[int, dict[str, Any]]]
CHAT_OK = {"choices": [{"message": {"content": "ok"}}]}
KEY_ENV = "ANYPDF2MD_LLM_API_KEY"


class FakeServer:
    def __init__(self, responder: Responder) -> None:
        self.requests: list[tuple[str, dict[str, Any], str | None]] = []
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                body = json.loads(raw) if raw else {}
                outer.requests.append((self.path, body, self.headers.get("Authorization")))
                status, payload = responder(self.path, body)
                data = json.dumps(payload).encode()
                self.send_response(status)
                if "location" in payload:
                    self.send_header("Location", payload["location"])
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self.do_POST()

        self.http = HTTPServer(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()


@pytest.fixture
def serve() -> Iterator[Callable[[Responder], FakeServer]]:
    servers: list[FakeServer] = []

    def _serve(responder: Responder) -> FakeServer:
        servers.append(FakeServer(responder))
        return servers[-1]

    yield _serve
    for server in servers:
        server.http.shutdown()
        server.http.server_close()


def _remote(**overrides: Any) -> LlmConfig:
    values = {"base_url": "https://api.example.com/v1", "model": "m", "allow_remote_host": True}
    return LlmConfig(**{**values, **overrides})


def test_ollama_models_are_discovered_and_vision_model_selected(serve: Any) -> None:
    capabilities = {
        "nomic-embed": ["embedding"],
        "text:3b": ["completion"],
        "big-vl:32b": ["completion", "vision"],
        "small-vl:8b": ["completion", "vision"],
    }

    def _ollama(path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if path == "/api/tags":
            return 200, {"models": [{"name": name} for name in capabilities]}
        if path == "/api/ps":
            return 200, {"models": []}
        if path == "/api/show":
            return 200, {"capabilities": capabilities[body["model"]]}
        return 404, {}

    client = OpenAICompatibleClient(LlmConfig(base_url=serve(_ollama).url))
    assert ModelInfo("nomic-embed", kind="embeddings") in client.discover_models()
    assert client.resolve_model() == "small-vl:8b"


def test_generic_server_falls_back_to_v1_models(serve: Any) -> None:
    def _generic(path: str, _body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return (200, {"data": [{"id": "only-model"}]}) if path == "/v1/models" else (404, {})

    assert OpenAICompatibleClient(LlmConfig(base_url=serve(_generic).url)).resolve_model() == (
        "only-model"
    )


def test_api_key_comes_from_configured_env_var(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(lambda _p, _b: (200, CHAT_OK))
    config = LlmConfig(base_url=server.url, model="m", api_key_env="MY_KEY")
    monkeypatch.delenv("MY_KEY", raising=False)
    OpenAICompatibleClient(config).chat_vision(system_prompt="s", user_text="t")
    monkeypatch.setenv("MY_KEY", "secret")
    OpenAICompatibleClient(config).chat_vision(system_prompt="s", user_text="t")
    assert [auth for _, _, auth in server.requests] == [None, "Bearer secret"]
    assert "secret" not in AppConfig(llm=config).model_dump_json()


def test_redirects_are_refused_so_the_key_stays_on_the_configured_host(
    serve: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(KEY_ENV, "secret")
    other = serve(lambda _p, _b: (200, CHAT_OK))
    server = serve(lambda _p, _b: (302, {"location": other.url}))
    client = OpenAICompatibleClient(LlmConfig(base_url=server.url, model="m"))
    with pytest.raises(LlmConnectionError):
        client.chat_vision(system_prompt="s", user_text="t")
    assert other.requests == []


def test_rejected_optional_params_are_adapted_once_and_remembered(serve: Any) -> None:
    def _strict(_path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        for name in ("max_tokens", "temperature", "reasoning_effort"):
            if name in body:
                return 400, {"error": f"Unsupported parameter: '{name}'."}
        return 200, CHAT_OK

    server = serve(_strict)
    client = OpenAICompatibleClient(LlmConfig(base_url=server.url, model="m", max_tokens=99))
    assert client.chat_vision(system_prompt="s", user_text="t") == "ok"
    assert len(server.requests) == 4
    assert server.requests[-1][1]["max_completion_tokens"] == 99
    client.chat_vision(system_prompt="s", user_text="t")
    assert len(server.requests) == 5


def test_other_http_errors_are_not_retried(serve: Any) -> None:
    server = serve(lambda _p, _b: (401, {"error": "bad key"}))
    client = OpenAICompatibleClient(LlmConfig(base_url=server.url, model="m"))
    with pytest.raises(LlmConnectionError, match="401"):
        client.chat_vision(system_prompt="s", user_text="t")
    assert len(server.requests) == 1


def test_external_api_needs_opt_in_model_and_https(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV, "secret")
    OpenAICompatibleClient(_remote()).validate_config()
    with pytest.raises(PrivacyViolationError, match="allow_remote_host"):
        OpenAICompatibleClient(_remote(allow_remote_host=False)).validate_config()
    with pytest.raises(PrivacyViolationError, match="HTTPS"):
        OpenAICompatibleClient(_remote(base_url="http://api.example.com/v1")).validate_config()
    with pytest.raises(LlmConnectionError, match="explicit model"):
        OpenAICompatibleClient(_remote(model="")).validate_config()


def test_misconfigured_review_fails_before_conversion() -> None:
    with pytest.raises(PrivacyViolationError):
        build_pipeline(AppConfig(llm=_remote(enabled=True, allow_remote_host=False)))


def test_external_review_is_recorded_in_document_warnings() -> None:
    client = OpenAICompatibleClient(_remote())
    doc = Document(
        source_pdf=Path("missing.pdf"), backend_name="b", markdown="x", metadata=Metadata()
    )
    with patch.object(client, "chat_vision", return_value="{}"):
        SelectiveVisionLlmReviewer(_remote(), client=client).review(doc, [])
    assert "api.example.com" in doc.warnings[0]


def test_ui_status_never_contacts_external_api(tmp_path: Path) -> None:
    config = tmp_path / "c.toml"
    config.write_text(
        '[llm]\nbase_url = "https://api.example.com/v1"\nmodel = "m"\nallow_remote_host = true\n',
        encoding="utf-8",
    )
    with patch.object(OpenAICompatibleClient, "_open") as opened:
        status = collect_llm_status(load_config(config))
    opened.assert_not_called()
    assert (status["is_remote"], status["host"]) == (True, "api.example.com")
    assert status["selected_model"] == "m"


def test_server_that_is_off_is_contacted_only_once(tmp_path: Path) -> None:
    """Each refused connection can take seconds on Windows."""
    config = tmp_path / "c.toml"
    config.write_text("", encoding="utf-8")
    refused = URLError(ConnectionRefusedError(61, "refused"))
    with patch.object(OpenAICompatibleClient, "_open", side_effect=refused) as opened:
        status = collect_llm_status(load_config(config))
    assert opened.call_count == 1
    assert status["reachable"] is False
    assert "Could not connect" in status["error"]
