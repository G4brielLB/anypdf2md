"""Registry for pluggable PdfBackend implementations (Open/Closed Principle)."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from importlib.metadata import EntryPoint

from anypdf2md.config.settings import ConversionConfig
from anypdf2md.domain.protocols import PdfBackend
from anypdf2md.plugins import BACKENDS_GROUP, PluginError, installed_plugins, load_plugin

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

    def is_available(self, name: str, config: ConversionConfig) -> bool:
        """Report availability without letting one broken plugin hide the other backends."""
        try:
            return self.get(name, config).is_available()
        except PluginError:
            return False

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
            try:
                backend = self._factories[key](config)
            except PluginError as exc:
                errors.append(str(exc))
                continue
            if backend.is_available():
                return backend
            errors.append(f"{name}: dependency not installed")

        raise BackendNotAvailableError(
            "No available PDF backend found (" + "; ".join(errors) + "). "
            'Install MinerU (uv tool install --python 3.12 "mineru>=4.5.2") and download its '
            "models (mineru-kit models download --tier standard --source huggingface), or "
            'reinstall with Docling (uv tool install --python 3.12 "anypdf2md[docling]").'
        )


def create_default_registry() -> BackendRegistry:
    """Build the registry with built-in backends plus those installed by other packages."""
    from anypdf2md.backends.docling import DoclingBackend
    from anypdf2md.backends.marker import MarkerBackend
    from anypdf2md.backends.mineru import MinerUBackend

    registry = BackendRegistry()
    for name, entry in installed_plugins(BACKENDS_GROUP).items():
        registry.register(name, partial(_build_plugin_backend, entry))
    # Registered last so a plugin can never replace a built-in backend
    registry.register("docling", DoclingBackend)
    registry.register("marker", MarkerBackend)
    registry.register("mineru", MinerUBackend)
    return registry


def _build_plugin_backend(entry: EntryPoint, config: ConversionConfig) -> PdfBackend:
    backend: PdfBackend = load_plugin(entry)(config)
    return backend
