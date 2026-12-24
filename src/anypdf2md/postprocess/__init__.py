"""Modular academic post-processors implementing domain.protocols.PostProcessor."""

from anypdf2md.postprocess.media import FigureAndTablePostProcessor
from anypdf2md.postprocess.noise import AcademicNoisePostProcessor
from anypdf2md.postprocess.pagination import PageAlignmentPostProcessor, PageMarkerPostProcessor
from anypdf2md.postprocess.structure import AcademicStructurePostProcessor

__all__ = [
    "AcademicNoisePostProcessor",
    "AcademicStructurePostProcessor",
    "FigureAndTablePostProcessor",
    "PageAlignmentPostProcessor",
    "PageMarkerPostProcessor",
]
