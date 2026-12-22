"""Unit tests for Better BibTeX compatible citekey generation."""

from __future__ import annotations

from pathlib import Path

from anypdf2md.config.settings import CitekeyConfig
from anypdf2md.domain.models import Metadata
from anypdf2md.services.citekey import BetterBibTexCitekeyGenerator


def test_generates_better_bibtex_citekey_from_metadata() -> None:
    gen = BetterBibTexCitekeyGenerator()
    meta = Metadata(
        title="The Optimization of Conditional Value-at-Risk",
        authors=["Rockafellar, R. Tyrrell", "Uryasev, Stanislav"],
        year=2000,
    )
    key = gen.generate(meta, Path("paper.pdf"))
    assert key == "rockafellar2000optimization"


def test_handles_accents_and_first_last_author_format() -> None:
    gen = BetterBibTexCitekeyGenerator()
    meta = Metadata(
        title="A Visão Computacional na Pecuária",
        authors=["João José da Conceição"],
        year=2025,
    )
    key = gen.generate(meta, Path("paper.pdf"))
    assert key == "conceicao2025visao"


def test_falls_back_to_zotero_style_filename() -> None:
    gen = BetterBibTexCitekeyGenerator()
    meta = Metadata()
    pdf = Path("Lakens et al. - 2018 - Equivalence Testing for Psychological Research.pdf")
    key = gen.generate(meta, pdf)
    assert key == "lakens2018equivalence"


def test_custom_pattern_and_casing() -> None:
    gen = BetterBibTexCitekeyGenerator(
        CitekeyConfig(pattern="[auth]_[year]_[shorttitle]", lowercase=False)
    )
    meta = Metadata(title="Deep Learning in Agriculture", authors=["Maria Silva"], year=2024)
    assert gen.generate(meta, Path("x.pdf")) == "Silva_2024_Deep"
