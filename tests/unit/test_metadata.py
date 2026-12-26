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
from anypdf2md.metadata.author_names import family_name_first, split_authors
from anypdf2md.metadata.general import GeneralMetadataExtractor
from anypdf2md.metadata.published_year import find_published_year
from anypdf2md.quality import FrontmatterQualityChecker
from anypdf2md.text_patterns import find_own_doi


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
    assert meta.authors == ["Wang, Liqiong", "Yang, Jinyu", "Zheng, Feng"]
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
        markdown=(
            "# Optimization of Conditional\nValue-at-Risk\n\n"
            "Secret PDF body that must never leave the machine."
        ),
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
            ["Gu, Albert", "Dao, Tri"],
        ),
        (
            "**Tim Dettmers**<sup>\u2217</sup>\n\n**Artidoro Pagnoni**\u2217\n\n"
            "**Ari Holtzman**\n\n"
            "University of Washington {tim,ari}@cs.washington.edu",
            ["Dettmers, Tim", "Pagnoni, Artidoro", "Holtzman, Ari"],
        ),
        (
            "**Albert Q. Jiang, Diego de las Casas, Lélio Renard Lavaud, Teven Le Scao, "
            + ", ".join(f"Person{c} Name{c}" for c in "ABCDEFGHIJKLMNOP")
            + "**",
            ["Albert Q. Jiang", "Diego de las Casas", "Lélio Renard Lavaud", "Teven Le Scao"]
            + [f"Person{c} Name{c}" for c in "ABCDEFGHIJKLMNOP"],
        ),
        (
            "Alice Smith1, Bob Jones2 and Carol Lee$^{3}$",
            ["Smith, Alice", "Jones, Bob", "Lee, Carol"],
        ),
        (
            r"**Ana Lima** \***, Rui Costa** \***, Maria de Souza**",
            ["Ana Lima", "Rui Costa", "Maria de Souza"],
        ),
        (
            "Ana Lima, Senior Member, IEEE, Rui Costa, Graduate Student Member, IEEE, "
            "and Eva Reis, Life Fellow, IEEE",
            ["Lima, Ana", "Costa, Rui", "Reis, Eva"],
        ),
        (
            "**Ana Lima**\u2217 Some Lab ana@lab.org\n\n**Łukasz Kaiser**<sup>\u2217</sup> "
            "Some Lab lukasz@lab.org\n\n**Rui Costa**\u2217 \u2021 rui@mail.org",
            ["Lima, Ana", "Kaiser, Łukasz", "Costa, Rui"],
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


@pytest.mark.parametrize(
    ("authors", "expected"),
    [
        (["Albert Q. Jiang", "R. T. Rockafellar"], ["Jiang, Albert Q.", "Rockafellar, R. T."]),
        (["Lima, Ana", "Rui Costa"], ["Lima, Ana", "Costa, Rui"]),
        # The family name may be one word or two: one doubt keeps the whole list as printed
        (["Rui Costa", "Gabriel García Márquez"], ["Rui Costa", "Gabriel García Márquez"]),
        (["Maria de Souza"], ["Maria de Souza"]),
        (["José Neto"], ["José Neto"]),
        (["Lee K."], ["Lee K."]),
        (["OpenAI"], ["OpenAI"]),
        (["Texas Instruments"], ["Texas Instruments"]),
        (["Banco Central"], ["Banco Central"]),
        ([], []),
    ],
)
def test_family_name_comes_first_only_when_it_is_certain(
    authors: list[str], expected: list[str]
) -> None:
    assert family_name_first(authors) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Wang, Liqiong; Yang, Jinyu", ["Wang, Liqiong", "Yang, Jinyu"]),
        ("Wang, Liqiong and Yang, Jinyu", ["Wang, Liqiong", "Yang, Jinyu"]),
        ("Silva, Ana", ["Silva, Ana"]),
        ("Liqiong Wang, Jinyu Yang and Feng Zheng", ["Liqiong Wang", "Jinyu Yang", "Feng Zheng"]),
        ("Ana Lima, Rui Costa", ["Ana Lima", "Rui Costa"]),
        ("Ana Lima; Rui Costa;", ["Ana Lima", "Rui Costa"]),
        ("Administrador", []),
        ("", []),
    ],
)
def test_comma_inside_a_name_does_not_split_it(raw: str, expected: list[str]) -> None:
    assert split_authors(raw) == expected


@pytest.mark.parametrize("heading", ["## References", "**Referências**", "# 7. Bibliography"])
def test_doi_of_a_cited_work_is_not_taken(heading: str) -> None:
    body = "# A Sufficiently Long Paper Title\n\nText.\n\n"
    cited = f"{heading}\n\n[1] Other work. https://doi.org/10.1000/cited\n"
    for markdown in (body + cited, body + "word " * 3000 + "\n\n" + cited):
        doc = Document(source_pdf=Path("paper.pdf"), backend_name="mineru", markdown=markdown)
        meta = LocalAcademicMetadataExtractor().extract(doc)
        assert (meta.doi, meta.url) == ("", "")


def _look_up(document: Document, message: dict[str, object]) -> Metadata:
    with patch.object(
        CrossRefDoiMetadataExtractor, "_fetch_crossref", return_value={"message": message}
    ):
        return CrossRefDoiMetadataExtractor(MetadataConfig(fetch_doi=True)).extract(document)


def _paper(title: str, markdown: str) -> Document:
    return Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown=markdown,
        metadata=Metadata(
            title=title,
            authors=["Lima, Ana"],
            year=2024,
            doi="10.1000/x",
            url="https://doi.org/10.1000/x",
        ),
    )


@pytest.mark.parametrize("registered", ["Monocular Depth Estimation in the Wild", "Editorial", ""])
def test_doi_of_another_work_does_not_replace_the_metadata(registered: str) -> None:
    doc = _paper("Counting Crops from Drones", "# Counting Crops from Drones\n\nEditorial text.")
    message: dict[str, object] = {
        "title": [registered],
        "author": [{"family": "Other", "given": "Person"}],
        "issued": {"date-parts": [[1999]]},
    }
    meta = _look_up(doc, message)

    assert (meta.title, meta.authors, meta.year) == (
        "Counting Crops from Drones",
        ["Lima, Ana"],
        2024,
    )
    assert (meta.doi, meta.url) == ("", "")
    assert len(doc.warnings) == 1
    assert "10.1000/x" in doc.warnings[0]


@pytest.mark.parametrize(
    ("title", "markdown", "message"),
    [
        # The PDF has a wrong title inside it, but the right one is printed
        (
            "untitled-3",
            "# Detecção de Plantas\nem Imagens Aéreas",
            {"title": ["Detecção de plantas em imagens aéreas"]},
        ),
        ("Counting Crops from Drones", "Body", {"title": ["Counting <i>Crops</i> from Drones."]}),
        (
            "Contagem de Plantas",
            "Body",
            {"title": ["X"], "original-title": ["Contagem de plantas"]},
        ),
        ("Editorial", "Body", {"title": ["Editorial"]}),
    ],
)
def test_doi_with_the_same_title_is_accepted(
    title: str, markdown: str, message: dict[str, object]
) -> None:
    doc = _paper(title, markdown)
    meta = _look_up(doc, message | {"issued": {"date-parts": [[2021]]}})
    assert (meta.year, meta.doi, doc.warnings) == (2021, "10.1000/x", [])


def test_title_inside_a_citation_does_not_confirm_the_doi() -> None:
    doc = _paper(
        "Treatment Guidelines",
        "# Treatment Guidelines\n\nGoldhirsch A, et al. Personalizing the treatment of women. "
        "Ann Oncol 2013. doi: 10.1000/x",
    )
    meta = _look_up(doc, {"title": ["Personalizing the treatment of women"]})
    assert (meta.title, meta.doi) == ("Treatment Guidelines", "")


@pytest.mark.parametrize("page", ["full", "abstract", "pdf"])
def test_doi_does_not_keep_the_page_of_the_publisher(page: str) -> None:
    assert find_own_doi(f"https://x.org/articles/10.3389/fpls.2017.01190/{page})") == (
        "10.3389/fpls.2017.01190"
    )


def test_doi_in_the_page_header_is_read_from_the_pdf() -> None:
    doc = Document(source_pdf=Path("paper.pdf"), backend_name="mineru", markdown="# Title\n\nText.")
    header = "DOI: 10.1590/2179-8966/2020/50341| ISSN: 2179-8966\r\nTitle\r\n"
    with patch("anypdf2md.metadata.local.read_first_page", return_value=header):
        assert LocalAcademicMetadataExtractor().extract(doc).doi == "10.1590/2179-8966/2020/50341"


@pytest.mark.parametrize(
    "embedded",
    ["219.pmd", "V36N2a05.indd", "RSP_46_3.indb", "D:\\JOURNAL 2013 - 28 de ou", "Layout 1"],
)
def test_file_name_of_the_publisher_is_not_the_title(embedded: str) -> None:
    title = "Produtividade do milho"
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown=f"# {title}(<sup>1</sup>)\n\nText.",
        sections=[Section(title=f"{title}(<sup>1</sup>)", level=1, page_number=1)],
        metadata=Metadata(title=embedded),
    )
    assert LocalAcademicMetadataExtractor().extract(doc).title == title
