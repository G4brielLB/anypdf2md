"""Pluggable PDF conversion backends."""

from anypdf2md.backends.docling import DoclingBackend
from anypdf2md.backends.marker import MarkerBackend
from anypdf2md.backends.mineru import MinerUBackend
from anypdf2md.backends.registry import BackendRegistry, create_default_registry

__all__ = [
    "BackendRegistry",
    "DoclingBackend",
    "MarkerBackend",
    "MinerUBackend",
    "create_default_registry",
]
