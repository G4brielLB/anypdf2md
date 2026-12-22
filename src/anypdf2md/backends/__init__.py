"""Pluggable PDF conversion backends."""

from anypdf2md.backends.docling import DoclingBackend
from anypdf2md.backends.registry import BackendRegistry, create_default_registry

__all__ = [
    "BackendRegistry",
    "DoclingBackend",
    "create_default_registry",
]
