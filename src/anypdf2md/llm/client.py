"""Privacy-guarded local OpenAI-compatible client for LM Studio (zero external dependencies)."""

from __future__ import annotations

import base64
import json
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import ProxyHandler, Request, build_opener, urlopen

from anypdf2md.config.settings import LlmConfig

_THINK_BLOCK_RE = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
_PARAM_SIZE_RE = re.compile(r"(?:^|[-_/@])(\d+(?:\.\d+)?)b(?=$|[-_/@])", re.IGNORECASE)


class PrivacyViolationError(RuntimeError):
    """Raised when an LLM request targets a non-local host without explicit opt-in."""


class LlmConnectionError(RuntimeError):
    """Raised when the local LM Studio server is unreachable or returns an error."""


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


class LocalOpenAIClient:
    """Minimal local-only OpenAI-compatible API client targeting LM Studio."""

    def __init__(self, config: LlmConfig) -> None:
        self._config = config
        self._resolved_model: str | None = None

    def ensure_privacy(self) -> None:
        """Enforce that PDF content is never sent to a remote host by default."""
        if not self._config.is_local_endpoint() and not self._config.allow_remote_host:
            raise PrivacyViolationError(
                f"Refusing to send PDF data to non-local LLM endpoint '{self._config.base_url}'. "
                "Use localhost / 127.0.0.1 (LM Studio) to preserve privacy."
            )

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

    def list_lmstudio_models(self) -> list[dict[str, Any]]:
        """Query LM Studio's `/api/v0/models` for loaded state and vision type (best-effort)."""
        self.ensure_privacy()
        parsed = urlparse(self._config.base_url)
        v0_url = f"{parsed.scheme}://{parsed.netloc}/api/v0/models"
        try:
            data = self._request_json(v0_url, method="GET")
        except LlmConnectionError:
            return []
        entries = data.get("data")
        if not isinstance(entries, list):
            return []
        return [e for e in entries if isinstance(e, dict) and isinstance(e.get("id"), str)]

    def resolve_model(self) -> str:
        """Return configured model or auto-detect the best loaded VLM/chat model."""
        if self._resolved_model:
            return self._resolved_model

        configured = self._config.model.strip()
        if configured and configured.lower() != "auto":
            self._resolved_model = configured
            return configured

        # Prefer LM Studio native metadata so we pick the model actually loaded in RAM
        v0_models = self.list_lmstudio_models()
        if v0_models:
            loaded_vlm = [
                m["id"] for m in v0_models if m.get("state") == "loaded" and m.get("type") == "vlm"
            ]
            loaded_chat = [
                m["id"]
                for m in v0_models
                if m.get("state") == "loaded" and m.get("type") != "embeddings"
            ]
            any_vlm = [m["id"] for m in v0_models if m.get("type") == "vlm"]
            available_ids = {str(m["id"]) for m in v0_models}
            preferred_hits = [
                pref for pref in self._config.preferred_models if pref in available_ids
            ]
            # When nothing is loaded in RAM and no preference matched, pick the lightest VLM
            lightest_vlm = sorted(any_vlm, key=self._estimate_param_billions)
            for bucket in (loaded_vlm, loaded_chat, preferred_hits, lightest_vlm):
                if bucket:
                    chosen = str(bucket[0])
                    self._resolved_model = chosen
                    return chosen

        models = self.list_models()
        if not models:
            raise LlmConnectionError(
                f"No models are currently loaded in LM Studio at '{self._config.base_url}'. "
                "Load a vision-capable model (e.g., qwen/qwen3.5-9b) and start the local server."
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
        """Send a single chat/vision completion request to the local LM Studio server."""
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
        try:
            response = self._request_json(url, method="POST", payload=payload)
        except LlmConnectionError:
            # Retry once without reasoning_effort for servers that do not recognize this field
            if "reasoning_effort" not in payload:
                raise
            payload.pop("reasoning_effort", None)
            response = self._request_json(url, method="POST", payload=payload)

        choices = response.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LlmConnectionError("LM Studio returned an empty choices list.")
        message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
        content = message.get("content", "")
        return str(content)

    def _open(self, request: Request) -> Any:
        """Open a request, bypassing system proxies so local traffic stays on this machine."""
        timeout = self._config.timeout_seconds
        if self._config.is_local_endpoint():
            return build_opener(ProxyHandler({})).open(request, timeout=timeout)
        return urlopen(request, timeout=timeout)

    def _request_json(
        self,
        url: str,
        *,
        method: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {
            "Accept": "application/json",
            "Authorization": "Bearer lm-studio",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"

        request = Request(url, data=body, headers=headers, method=method)
        try:
            with self._open(request) as resp:
                parsed: Any = json.loads(resp.read().decode("utf-8"))
                return parsed if isinstance(parsed, dict) else {}
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise LlmConnectionError(f"LM Studio HTTP {exc.code} at {url}: {detail}") from exc
        except ValueError as exc:
            raise LlmConnectionError(f"LM Studio returned invalid JSON at {url}: {exc}") from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise LlmConnectionError(
                f"Could not connect to local LM Studio server at '{self._config.base_url}': {exc}"
            ) from exc
