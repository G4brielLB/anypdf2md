"""Privacy-guarded OpenAI-compatible client: LM Studio, Ollama, or an opted-in external API."""

from __future__ import annotations

import base64
import json
import os
import re
from collections.abc import Sequence
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from anypdf2md.config.settings import LlmConfig
from anypdf2md.llm.discovery import DEFAULT_DISCOVERIES, ModelDiscovery, ModelInfo

_THINK_BLOCK_RE = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
_PARAM_SIZE_RE = re.compile(r"(?:^|[-_/@:])(\d+(?:\.\d+)?)b(?=$|[-_/@:])", re.IGNORECASE)


class PrivacyViolationError(RuntimeError):
    """Raised when an LLM request targets a non-local host without explicit opt-in."""


class LlmConnectionError(RuntimeError):
    """Raised when the LLM server is misconfigured, unreachable, or returns an error."""


class LlmUnreachableError(LlmConnectionError):
    """Raised when nothing listens at the address, so other paths are not worth trying."""


class LlmHttpError(LlmConnectionError):
    """Raised when the LLM server answers with an HTTP error status."""

    def __init__(self, message: str, *, status: int, detail: str) -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail


class _NoRedirect(HTTPRedirectHandler):
    """Refuses redirects, which could forward the API key to another host."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from LLM output, stripping Qwen `<think>` blocks and fences."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text).strip()
    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed: Any = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    return {}


class OpenAICompatibleClient:
    """Minimal client for any OpenAI-compatible chat API, restricted to localhost by default."""

    def __init__(
        self,
        config: LlmConfig,
        *,
        discoveries: Sequence[ModelDiscovery] = DEFAULT_DISCOVERIES,
    ) -> None:
        self._config = config
        self._discoveries = tuple(discoveries)
        self._resolved_model: str | None = None
        self._rejected_params: set[str] = set()

    @property
    def is_remote(self) -> bool:
        return not self._config.is_local_endpoint()

    @property
    def host(self) -> str:
        return urlparse(self._config.base_url).hostname or ""

    def ensure_privacy(self) -> None:
        """Refuse remote hosts without explicit opt-in, and never expose the API key over HTTP."""
        if not self.is_remote:
            return
        if not self._config.allow_remote_host:
            raise PrivacyViolationError(
                f"Refusing to send PDF data to non-local LLM endpoint '{self._config.base_url}'. "
                "Use a local server (LM Studio, Ollama), or set llm.allow_remote_host = true to "
                "accept that flagged pages leave this machine."
            )
        if self._api_key() and urlparse(self._config.base_url).scheme != "https":
            raise PrivacyViolationError(
                f"Refusing to send the API key to '{self._config.base_url}' without HTTPS."
            )

    def validate_config(self) -> None:
        """Check, without any network access, that a review can be attempted."""
        self.ensure_privacy()
        if self.is_remote and not self._configured_model():
            raise LlmConnectionError(
                "External LLM APIs require an explicit model: set llm.model or use --llm-model."
            )

    def _configured_model(self) -> str:
        model = self._config.model.strip()
        return "" if model.lower() == "auto" else model

    def _api_key(self) -> str:
        name = self._config.api_key_env.strip()
        return os.environ.get(name, "").strip() if name else ""

    def list_models(self) -> list[str]:
        """Fetch loaded model identifiers from `GET <base_url>/models`."""
        self.ensure_privacy()
        url = f"{self._config.base_url}/models"
        data = self._request_json(url, method="GET")
        entries = data.get("data")
        if not isinstance(entries, list):
            return []
        models: list[str] = []
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                models.append(entry["id"])
        return models

    def discover_models(self) -> list[ModelInfo]:
        """List models with load state and vision support when the local server exposes them."""
        self.ensure_privacy()
        if not self.is_remote:
            for discovery in self._discoveries:
                found = discovery.discover(self._fetch_native)
                if found:
                    return found
        return [ModelInfo(id=model_id) for model_id in self.list_models()]

    def _fetch_native(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        parsed = urlparse(self._config.base_url)
        url = f"{parsed.scheme}://{parsed.netloc}{path}"
        try:
            return self._request_json(url, method="POST" if payload else "GET", payload=payload)
        except LlmUnreachableError:
            raise
        except LlmConnectionError:
            return {}

    def resolve_model(self) -> str:
        """Return the configured model or auto-detect the best one on a local server."""
        if self._resolved_model:
            return self._resolved_model

        self.validate_config()
        configured = self._configured_model()
        if configured:
            self._resolved_model = configured
            return configured

        # Prefer native metadata so we pick the model actually loaded in RAM
        found = self.discover_models()
        if any(m.kind != "unknown" for m in found):
            loaded_vlm = [m.id for m in found if m.loaded and m.kind == "vlm"]
            loaded_chat = [m.id for m in found if m.loaded and m.kind != "embeddings"]
            available_ids = {m.id for m in found}
            preferred_hits = [
                pref for pref in self._config.preferred_models if pref in available_ids
            ]
            # When nothing is loaded in RAM and no preference matched, pick the lightest VLM
            lightest_vlm = sorted(
                (m.id for m in found if m.kind == "vlm"), key=self._estimate_param_billions
            )
            for bucket in (loaded_vlm, loaded_chat, preferred_hits, lightest_vlm):
                if bucket:
                    self._resolved_model = bucket[0]
                    return bucket[0]

        models = [m.id for m in found if m.kind != "embeddings"]
        if not models:
            raise LlmConnectionError(
                f"No usable models found on the LLM server at '{self._config.base_url}'. "
                "Load or pull a vision-capable model, or set llm.model."
            )

        # Prefer non-embedding models when multiple models are loaded
        non_embed = [m for m in models if "embed" not in m.lower()]
        preferred_hits = [p for p in self._config.preferred_models if p in non_embed]
        if preferred_hits:
            chosen = preferred_hits[0]
        elif non_embed:
            chosen = sorted(non_embed, key=self._estimate_param_billions)[0]
        else:
            chosen = models[0]
        self._resolved_model = chosen
        return chosen

    @staticmethod
    def _estimate_param_billions(model_id: str) -> float:
        """Extract parameter count in billions (e.g., '9b' -> 9.0) to prefer lighter JIT models."""
        match = _PARAM_SIZE_RE.search(model_id)
        if match:
            return float(match.group(1))
        return 999.0

    def chat_vision(
        self,
        *,
        system_prompt: str,
        user_text: str,
        image_png_bytes: bytes | None = None,
    ) -> str:
        """Send a single chat/vision completion request."""
        self.ensure_privacy()
        model = self.resolve_model()

        user_content: str | list[dict[str, Any]]
        if image_png_bytes:
            b64 = base64.b64encode(image_png_bytes).decode("ascii")
            user_content = [
                {"type": "text", "text": user_text},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{b64}"},
                },
            ]
        else:
            user_content = user_text

        payload: dict[str, Any] = {
            "model": model,
            "temperature": self._config.temperature,
            "max_tokens": self._config.max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        if self._config.reasoning_effort.strip():
            payload["reasoning_effort"] = self._config.reasoning_effort.strip()

        url = f"{self._config.base_url}/chat/completions"
        response = self._post_chat(url, payload)

        choices = response.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LlmConnectionError("The LLM server returned an empty choices list.")
        message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
        content = message.get("content", "")
        return str(content)

    def _post_chat(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        """POST a chat request, adapting to optional parameters that a server rejects."""
        for name in self._rejected_params:
            self._drop_param(payload, name)
        while True:
            try:
                return self._request_json(url, method="POST", payload=payload)
            except LlmHttpError as exc:
                rejected = self._find_rejected_param(exc, payload)
                if rejected is None:
                    raise
                self._rejected_params.add(rejected)
                self._drop_param(payload, rejected)

    @staticmethod
    def _find_rejected_param(exc: LlmHttpError, payload: dict[str, Any]) -> str | None:
        if exc.status not in {400, 422}:
            return None
        optional = [p for p in ("reasoning_effort", "max_tokens", "temperature") if p in payload]
        named = [p for p in optional if re.search(rf"\b{p}\b", exc.detail)]
        if named:
            return named[0]
        # Some servers reject unknown fields without naming them
        return "reasoning_effort" if "reasoning_effort" in optional else None

    @staticmethod
    def _drop_param(payload: dict[str, Any], name: str) -> None:
        value = payload.pop(name, None)
        if name == "max_tokens" and value is not None:
            payload["max_completion_tokens"] = value

    def _open(self, request: Request) -> Any:
        """Open a request without redirects; local traffic also bypasses system proxies."""
        opener = (
            build_opener(_NoRedirect)
            if self.is_remote
            else build_opener(_NoRedirect, ProxyHandler({}))
        )
        return opener.open(request, timeout=self._config.timeout_seconds)

    def _request_json(
        self,
        url: str,
        *,
        method: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json", "User-Agent": "anypdf2md"}
        api_key = self._api_key()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if body is not None:
            headers["Content-Type"] = "application/json"

        request = Request(url, data=body, headers=headers, method=method)
        try:
            with self._open(request) as resp:
                parsed: Any = json.loads(resp.read().decode("utf-8"))
                return parsed if isinstance(parsed, dict) else {}
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise LlmHttpError(
                f"LLM server returned HTTP {exc.code} at {url}: {detail[:300]}",
                status=exc.code,
                detail=detail,
            ) from exc
        except ValueError as exc:
            raise LlmConnectionError(f"LLM server returned invalid JSON at {url}: {exc}") from exc
        except (URLError, TimeoutError, OSError) as exc:
            reason = exc.reason if isinstance(exc, URLError) else exc
            is_refused = isinstance(reason, ConnectionRefusedError)
            raise (LlmUnreachableError if is_refused else LlmConnectionError)(
                f"Could not connect to the LLM server at '{self._config.base_url}': {exc}"
            ) from exc
