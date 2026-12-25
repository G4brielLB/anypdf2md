"""Unit tests for local academic and fail-safe CrossRef DOI metadata extractors."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

import pytest

from anypdf2md.config.settings import MetadataConfig
from anypdf2md.domain.models import Document, Metadata, Section
from anypdf2md.metadata import CrossRefDoiMetadataExtractor, LocalAcademicMetadataExtractor
from anypdf2md.metadata.general import GeneralMetadataExtractor
from anypdf2md.metadata.published_year import find_published_year
from anypdf2md.quality import FrontmatterQualityChecker


def test_local_extractor_extracts_title_authors_abstract_keywords_and_doi() -> None:
    markdown = (
        "# Depth-Aware Concealed Crop Detection in Dense Scenes\n\n"
        "Liqiong Wang1,2, Jinyu Yang3, Feng Zheng3\n\n"
        "Department of Computer Science, Southern University\n\n"
        "## Abstract\n\n"
        "We introduce Concealed Crop Detection and a large-scale RGB-D dataset.\n\n"
        "Keywords: concealed object detection; smart agriculture; RGB-D.\n\n"
        "## 1. Introduction\n\n"
        "Published in CVPR 2024. DOI: 10.1109/CVPR52733.2024.01628.\n"
    )
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown=markdown,
        sections=[
            Section(
                title="Depth-Aware Concealed Crop Detection in Dense Scenes", level=1, page_number=1
            ),
            Section(title="Abstract", level=2, page_number=1),
        ],
        metadata=Metadata(title="Microsoft Word - draft.docx"),
    )

    meta = LocalAcademicMetadataExtractor().extract(doc)
    assert meta.title == "Depth-Aware Concealed Crop Detection in Dense Scenes"
    assert meta.authors == ["Liqiong Wang", "Jinyu Yang", "Feng Zheng"]
    assert "Concealed Crop Detection" in meta.abstract
    assert meta.keywords == ["concealed object detection", "smart agriculture", "RGB-D"]
    assert meta.doi == "10.1109/CVPR52733.2024.01628"
    assert meta.year == 2024


def test_crossref_extractor_enriches_metadata_sending_only_doi() -> None:
    captured_urls: list[str] = []

    class _FakeResponse(io.BytesIO):
        status = 200

        def __enter__(self) -> _FakeResponse:
            return self

        def __exit__(self, *_args: object) -> None:
            self.close()

    payload = {
        "message": {
            "title": ["Optimization of Conditional Value-at-Risk"],
            "author": [
                {"family": "Rockafellar", "given": "R. Tyrrell"},
                {"family": "Uryasev", "given": "Stanislav"},
            ],
            "container-title": ["Journal of Risk"],
            "published-print": {"date-parts": [[2000, 3]]},
            "URL": "https://doi.org/10.21314/jor.2000.038",
            "abstract": "<jats:p>We study CVaR optimization.</jats:p>",
        }
    }

    def _fake_urlopen(req: object, timeout: float = 5.0) -> _FakeResponse:
        captured_urls.append(getattr(req, "full_url", ""))
        return _FakeResponse(json.dumps(payload).encode("utf-8"))

    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown="Secret PDF body that must never leave the machine.",
        metadata=Metadata(doi="10.21314/jor.2000.038"),
    )

    with patch("anypdf2md.metadata.doi.urlopen", side_effect=_fake_urlopen):
        meta = CrossRefDoiMetadataExtractor(MetadataConfig(fetch_doi=True)).extract(doc)

    assert len(captured_urls) == 1
    assert captured_urls[0] == "https://api.crossref.org/works/10.21314%2Fjor.2000.038"
    assert "Secret PDF" not in captured_urls[0]
    assert meta.title == "Optimization of Conditional Value-at-Risk"
    assert meta.authors == ["Rockafellar, R. Tyrrell", "Uryasev, Stanislav"]
    assert meta.journal == "Journal of Risk"
    assert meta.year == 2000
    assert meta.abstract == "We study CVaR optimization."


def test_crossref_extractor_is_fail_safe_when_offline() -> None:
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown="Body",
        metadata=Metadata(title="Local Title", doi="10.1000/offline"),
    )
    with patch("anypdf2md.metadata.doi.urlopen", side_effect=URLError("offline")):
        meta = CrossRefDoiMetadataExtractor(MetadataConfig(fetch_doi=True)).extract(doc)

    assert meta.title == "Local Title"
    assert any("DOI lookup skipped" in w for w in doc.warnings)


def test_local_extractor_strips_bold_prefix_from_inline_abstract() -> None:
    doc = Document(
        source_pdf=Path("agriculture-14-01571-v3.pdf"),
        backend_name="mineru",
        markdown=(
            "# Pig Weight Estimation\n\n"
            "**Abstract:** The meat industry relies on vision.\n\n"
            "## 1. Intro\n"
        ),
    )
    meta = LocalAcademicMetadataExtractor().extract(doc)
    assert meta.abstract == "The meat industry relies on vision."


def test_crossref_extractor_skips_when_disabled() -> None:
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown="Body",
        metadata=Metadata(title="Local Title", doi="10.1000/test"),
    )
    with patch("anypdf2md.metadata.doi.urlopen") as mock_open:
        CrossRefDoiMetadataExtractor(MetadataConfig(fetch_doi=False)).extract(doc)
    mock_open.assert_not_called()


@pytest.mark.parametrize(
    ("author_block", "expected"),
    [
        (
            "Albert Gu\u2217and Tri Dao\u2217\n\nMachine Learning Department",
            ["Albert Gu", "Tri Dao"],
        ),
        (
            "**Tim Dettmers**<sup>\u2217</sup>\n\n**Artidoro Pagnoni**\u2217\n\n"
            "**Ari Holtzman**\n\n"
            "University of Washington {tim,ari}@cs.washington.edu",
            ["Tim Dettmers", "Artidoro Pagnoni", "Ari Holtzman"],
        ),
        (
            "**Albert Q. Jiang, Diego de las Casas, Lélio Renard Lavaud, Teven Le Scao, "
            + ", ".join(f"Person{c} Name{c}" for c in "ABCDEFGHIJKLMNOP")
            + "**",
            ["Albert Q. Jiang", "Diego de las Casas", "Lélio Renard Lavaud", "Teven Le Scao"]
            + [f"Person{c} Name{c}" for c in "ABCDEFGHIJKLMNOP"],
        ),
        ("Alice Smith1, Bob Jones2 and Carol Lee$^{3}$", ["Alice Smith", "Bob Jones", "Carol Lee"]),
        (
            r"**Ana Lima** \***, Rui Costa** \***, Maria de Souza**",
            ["Ana Lima", "Rui Costa", "Maria de Souza"],
        ),
        (
            "Ana Lima, Senior Member, IEEE, Rui Costa, Graduate Student Member, IEEE, "
            "and Eva Reis, Life Fellow, IEEE",
            ["Ana Lima", "Rui Costa", "Eva Reis"],
        ),
        (
            "**Ana Lima**\u2217 Some Lab ana@lab.org\n\n**Łukasz Kaiser**<sup>\u2217</sup> "
            "Some Lab lukasz@lab.org\n\n**Rui Costa**\u2217 \u2021 rui@mail.org",
            ["Ana Lima", "Łukasz Kaiser", "Rui Costa"],
        ),
        ("We present a new method, which is fast, and works well on all tasks.", []),
    ],
)
def test_authors_are_extracted_from_common_title_page_layouts(
    author_block: str, expected: list[str]
) -> None:
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown=f"# A Sufficiently Long Paper Title\n\n{author_block}\n\n## Abstract\n\nText.",
    )
    assert LocalAcademicMetadataExtractor().extract(doc).authors == expected


@pytest.mark.parametrize(
    ("first_page", "expected"),
    [
        (
            "Body\r\n31st Conference on Neural Systems (NIPS 2017), Long Beach.\r\n"
            "arXiv:1706.03762v7 [cs.CL] 2 Aug 2023",
            2017,
        ),
        ("arXiv:1501.00102v2 [cs.CV] 6 Jun 2016", 2015),
        ("Copyright 2019 The Authors", 2019),
        ("\u00a9 2021 Elsevier", 2021),
        ("We use the data of the 2014 Conference on Vision.", None),
    ],
)
def test_published_year_comes_from_the_venue_and_not_from_a_citation(
    first_page: str, expected: int | None
) -> None:
    assert find_published_year(first_page) == expected


@pytest.mark.parametrize(
    ("name", "printed", "year", "is_guess"),
    [
        ("paper.pdf", "Copyright 2017 The Authors", 2017, False),
        ("Lima - 2016 - Title.pdf", "Copyright 2017 The Authors", 2016, False),
        ("paper.pdf", "", 2024, True),
    ],
)
def test_file_date_is_only_the_last_choice_for_the_year(
    name: str, printed: str, year: int, is_guess: bool
) -> None:
    doc = Document(Path(name), "mineru", "Body", metadata=Metadata(year=2024, year_is_guess=True))
    with patch("anypdf2md.metadata.local.read_first_page", return_value=printed):
        meta = LocalAcademicMetadataExtractor().extract(doc)
    assert (meta.year, meta.year_is_guess) == (year, is_guess)
    codes = {issue.code for issue in FrontmatterQualityChecker().check(doc)}
    assert ("YEAR_FROM_FILE_DATE" in codes) is is_guess


def test_general_documents_do_not_use_the_file_date_as_year() -> None:
    doc = Document(Path("scan.pdf"), "mineru", "Body", metadata=Metadata(year=2010))
    doc.metadata.year_is_guess = True
    assert GeneralMetadataExtractor().extract(doc).year is None


def test_abstract_has_no_footnotes_or_tags() -> None:
    markdown = (
        "# Title\n\n## Abstract\n\nWe use H<sub>2</sub>O when a < b.\n\n"
        "<small><sup>*</sup>Equal contribution.</small>\n\n<!-- page: 2 -->\n\n## 1 Intro\n"
    )
    doc = Document(Path("paper.pdf"), "mineru", markdown)
    assert LocalAcademicMetadataExtractor().extract(doc).abstract == "We use H2O when a < b."
