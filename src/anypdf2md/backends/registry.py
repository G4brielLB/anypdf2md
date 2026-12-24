"""Registry for pluggable PdfBackend implementations (Open/Closed Principle)."""

from __future__ import annotations

from collections.abc import Callable

from anypdf2md.config.settings import ConversionConfig
from anypdf2md.domain.protocols import PdfBackend

BackendFactory = Callable[[ConversionConfig], PdfBackend]


class BackendNotAvailableError(RuntimeError):
    """Raised when neither the requested backend nor any fallback is available."""


class BackendRegistry:
    """Stores backend factories by name and resolves available backends with fallback."""

    def __init__(self) -> None:
        self._factories: dict[str, BackendFactory] = {}

    def register(self, name: str, factory: BackendFactory) -> None:
        self._factories[name.lower()] = factory

    def list_names(self) -> list[str]:
        return sorted(self._factories.keys())

    def get(self, name: str, config: ConversionConfig) -> PdfBackend:
        key = name.lower()
        if key not in self._factories:
            available = ", ".join(self.list_names())
            raise KeyError(f"Unknown backend {name!r}. Registered backends: {available}")
        return self._factories[key](config)

    def resolve(
        self,
        preferred_name: str,
        config: ConversionConfig,
        fallback_names: list[str] | None = None,
    ) -> PdfBackend:
        candidates = [preferred_name, *(fallback_names or [])]
        seen: set[str] = set()
        errors: list[str] = []

        for name in candidates:
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            if key not in self._factories:
                errors.append(f"{name}: not registered")
                continue
            backend = self._factories[key](config)
            if backend.is_available():
                return backend
            errors.append(f"{name}: dependency not installed")

        raise BackendNotAvailableError(
            "No available PDF backend found (" + "; ".join(errors) + "). "
            "Install MinerU (uv tool install --python 3.12 mineru) or the 'docling' extra."
        )


def create_default_registry() -> BackendRegistry:
    """Build the default registry with built-in backends."""
    from anypdf2md.backends.docling import DoclingBackend
    from anypdf2md.backends.marker import MarkerBackend
    from anypdf2md.backends.mineru import MinerUBackend

    registry = BackendRegistry()
    registry.register("docling", lambda cfg: DoclingBackend(cfg))
    registry.register("marker", lambda cfg: MarkerBackend(cfg))
    registry.register("mineru", lambda cfg: MinerUBackend(cfg))
    return registry
