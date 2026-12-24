"""Pluggable model discovery for local OpenAI-compatible servers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """A model offered by an LLM server (`kind`: vlm, llm, embeddings, or unknown)."""

    id: str
    loaded: bool = False
    kind: str = "unknown"


class JsonFetcher(Protocol):
    """Requests JSON from a path on the server root; returns {} when unavailable."""

    def __call__(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]: ...


class ModelDiscovery(Protocol):
    """Reads a server's native API; returns an empty list if it is a different server."""

    def discover(self, fetch: JsonFetcher) -> list[ModelInfo]: ...


def _dict_entries(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    entries = data.get(key)
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


class LmStudioDiscovery:
    """Uses LM Studio's `/api/v0/models` for load state and vision support."""

    def discover(self, fetch: JsonFetcher) -> list[ModelInfo]:
        return [
            ModelInfo(
                id=entry["id"],
                loaded=entry.get("state") == "loaded",
                kind=str(entry.get("type") or "unknown"),
            )
            for entry in _dict_entries(fetch("/api/v0/models"), "data")
            if isinstance(entry.get("id"), str)
        ]


class OllamaDiscovery:
    """Uses Ollama's `/api/tags`, `/api/ps`, and `/api/show` for the same information."""

    def discover(self, fetch: JsonFetcher) -> list[ModelInfo]:
        names = [
            entry["name"]
            for entry in _dict_entries(fetch("/api/tags"), "models")
            if isinstance(entry.get("name"), str)
        ]
        if not names:
            return []
        loaded = {entry.get("name") for entry in _dict_entries(fetch("/api/ps"), "models")}
        return [
            ModelInfo(
                id=name,
                loaded=name in loaded,
                kind=self._kind(fetch("/api/show", {"model": name}).get("capabilities")),
            )
            for name in names
        ]

    @staticmethod
    def _kind(capabilities: object) -> str:
        if not isinstance(capabilities, list):
            return "unknown"
        if "vision" in capabilities:
            return "vlm"
        return "llm" if "completion" in capabilities else "embeddings"


DEFAULT_DISCOVERIES: tuple[ModelDiscovery, ...] = (LmStudioDiscovery(), OllamaDiscovery())
