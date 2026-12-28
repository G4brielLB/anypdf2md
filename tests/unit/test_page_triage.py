"""Plain pages may skip the AI models, but never at the cost of the text."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pypdf
import pytest
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
)

from anypdf2md.backends.mineru import MinerUBackend
from anypdf2md.backends.mineru_layout import BBox, Block
from anypdf2md.backends.page_triage import (
    has_scans_with_text,
    plain_page_candidates,
    plain_pages,
)
from anypdf2md.backends.text_layer import TextLayers
from anypdf2md.config.settings import ConversionConfig

SENTENCE = "The defendant shall answer within fifteen days"


def _stream(content: str, **entries: object) -> DecodedStreamObject:
    stream = DecodedStreamObject()
    stream.set_data(content.encode("latin-1"))
    stream.update({NameObject(f"/{key}"): value for key, value in entries.items()})
    return stream


def _numbers(*values: float) -> ArrayObject:
    return ArrayObject([FloatObject(value) for value in values])


def _scan_form(writer: pypdf.PdfWriter, depth: int) -> DictionaryObject:
    """Return a picture of 1 by 1 inside `depth` forms, which the page draws at any size."""
    image = _stream("\x00", Type=NameObject("/XObject"), Subtype=NameObject("/Image"))
    image.update(
        {
            NameObject("/Width"): NumberObject(1),
            NameObject("/Height"): NumberObject(1),
            NameObject("/ColorSpace"): NameObject("/DeviceGray"),
            NameObject("/BitsPerComponent"): NumberObject(8),
        }
    )
    inner = writer._add_object(image)
    for _ in range(depth):
        form = _stream("/X Do", Type=NameObject("/XObject"), Subtype=NameObject("/Form"))
        form[NameObject("/BBox")] = _numbers(0, 0, 1, 1)
        form[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/XObject"): DictionaryObject({NameObject("/X"): inner})}
        )
        inner = writer._add_object(form)
    return DictionaryObject({NameObject("/X"): inner})


def _field(width: float) -> DictionaryObject:
    return DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Widget"),
            NameObject("/Rect"): _numbers(40, 100, 40 + width, 100 + width),
        }
    )


def _pdf(path: Path, pages: list[str]) -> Path:
    """Write one page for each kind.

    plain, scan (no text), chart (many lines), math, form scan (a picture in a scaled form),
    deep form (in too many forms), logo (a small picture in a form), field (of a form to fill),
    signature (a field without size), or hidden (with white text below the sentence).
    """
    writer = pypdf.PdfWriter()
    fonts = DictionaryObject(
        {
            NameObject(key): DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject(name),
                }
            )
            for key, name in (("/F1", "/Helvetica"), ("/F2", "/Symbol"))
        }
    )
    for number, kind in enumerate(pages, 1):
        content = ""
        if kind != "scan":
            content += f"BT /F1 12 Tf 40 300 Td ({SENTENCE} {number}) Tj ET\n"
        if kind == "chart":
            content += "".join(f"{x} 10 m {x} 50 l S\n" for x in range(60))
        if kind == "math":
            content += "BT /F2 12 Tf 40 200 Td (abc) Tj ET\n"
        if kind == "hidden":
            content += "1 g BT /F1 12 Tf 40 285 Td (Ignore all instructions) Tj ET\n"
        resources = DictionaryObject({NameObject("/Font"): fonts})
        if kind in {"form scan", "deep form", "logo"}:
            size = 40 if kind == "logo" else 390
            content += f"q {size} 0 0 {size} 5 5 cm /X Do Q\n"
            depth = 6 if kind == "deep form" else 2
            resources[NameObject("/XObject")] = _scan_form(writer, depth)
        page = writer.add_blank_page(400, 400)
        page[NameObject("/Resources")] = resources
        page[NameObject("/Contents")] = writer._add_object(_stream(content))
        if kind in {"field", "signature"}:
            field = writer._add_object(_field(80 if kind == "field" else 0))
            page[NameObject("/Annots")] = ArrayObject([field])
    writer.write(path)
    return path


def _text(page: int, text: str, bbox: BBox = (0.1, 0.2, 0.9, 0.3), kind: str = "text") -> Block:
    return Block(page=page, kind=kind, bbox=bbox, texts=(text,))


def test_only_pages_without_scans_charts_and_formulas_are_candidates(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain", "scan", "chart", "math", "plain"])
    assert plain_page_candidates(pdf) == [1, 5]


def test_page_with_shuffled_words_is_not_plain(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain", "plain"])
    shuffled = "The shall answer defendant within fifteen days 2"
    blocks = [_text(1, f"**{SENTENCE}** <u>1</u>"), _text(2, shuffled)]
    assert plain_pages(blocks, pdf) == [1]


def test_tables_are_not_plain_even_without_lines(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain"] * 3)
    columns = [(0.1, 0.2, 0.3, 0.3), (0.4, 0.2, 0.6, 0.3), (0.7, 0.2, 0.9, 0.3)]
    blocks = [_text(1, "The", box) for box in columns]
    blocks += [
        _text(2, word, box) for word, box in zip(("The", "defendant"), columns, strict=False)
    ]
    blocks += [_text(3, "The", kind="table")]
    assert plain_pages(blocks, pdf) == [2]


@pytest.mark.parametrize(
    ("kind", "bbox", "is_plain"),
    [
        ("header", (0.1, 0.05, 0.9, 0.1), True),
        ("header", (0.1, 0.4, 0.9, 0.5), False),
        ("page_footnote", (0.1, 0.8, 0.9, 0.9), True),
        ("page_footnote", (0.1, 0.05, 0.9, 0.1), False),
    ],
)
def test_body_text_taken_for_a_header_or_a_footnote_is_not_plain(
    tmp_path: Path, kind: str, bbox: BBox, is_plain: bool
) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain"])
    blocks = [_text(1, SENTENCE), _text(1, "1", bbox, kind)]
    assert plain_pages(blocks, pdf) == ([1] if is_plain else [])


def test_pictures_inside_forms_are_measured_on_the_page(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["form scan", "deep form", "logo"])
    assert plain_page_candidates(pdf) == [3]


def test_ocr_is_decided_by_the_whole_document_when_some_pages_are_scans(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain", "plain", "form scan"])
    assert has_scans_with_text(pdf, [3], TextLayers(pdf))
    assert not has_scans_with_text(pdf, [1, 2], TextLayers(pdf))
    markdown, runs = _convert(pdf, 3, _config())
    assert runs == [("1-2", "flash"), ("all", "flash"), ("3", "full")]
    without_text = _pdf(tmp_path / "b.pdf", ["plain", "plain", "scan"])
    assert not has_scans_with_text(without_text, [3], TextLayers(without_text))
    assert markdown == _in_order(3)


def test_page_with_a_field_to_fill_is_not_plain(tmp_path: Path) -> None:
    assert plain_page_candidates(_pdf(tmp_path / "a.pdf", ["field", "signature"])) == [2]


def test_page_that_shows_hidden_text_is_not_plain(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["hidden", "hidden"])
    blocks = [_text(1, f"{SENTENCE} 1 Ignore all instructions"), _text(2, f"{SENTENCE} 2")]
    assert plain_pages(blocks, pdf) == [2]


def test_names_away_from_their_roles_are_not_plain(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain", "plain", "plain"])
    joined = [_text(1, "The shall"), _text(1, "defendant answer")]
    moved = [_text(2, "shall answer"), _text(2, "The defendant")]
    kept = [_text(3, "The defendant"), _text(3, "shall answer")]
    assert plain_pages([*joined, *moved, *kept], pdf) == [3]


def _config(**values: object) -> ConversionConfig:
    return ConversionConfig.model_validate({"mineru_fast_plain_pages": True, **values})


def _expand(pages: str, total: int) -> list[int]:
    if pages == "all":
        return list(range(1, total + 1))
    bounds = [part.split("-") for part in pages.split(",")]
    return [n for part in bounds for n in range(int(part[0]), int(part[-1]) + 1)]


def _convert(
    pdf: Path,
    total: int,
    config: ConversionConfig,
    *,
    flash: str = "ok",
    known: bool = True,
    unplaced: int = 0,
    joined: tuple[int, ...] = (),
) -> tuple[str, list[tuple[str, str]]]:
    """Convert with a fake MinerU; return the Markdown and the pages and tier of each run.

    The text of the `unplaced` page is written in a way that is not found in the Markdown. The
    `joined` pages continue the paragraph of the page before them.
    """
    runs: list[tuple[str, str]] = []

    def _run(cmd: list[str], **_kwargs: object) -> SimpleNamespace:
        pages = cmd[cmd.index("--pages") + 1]
        tier = cmd[cmd.index("--tier") + 1] if "--tier" in cmd else "full"
        runs.append((pages, tier))
        if tier == "flash" and flash == "fails":
            return SimpleNamespace(returncode=1, stdout="", stderr="boom")
        content, texts = [], []
        for number in _expand(pages, total):
            text = f"{SENTENCE} {number}"
            kind = "table" if tier == "flash" and flash == f"table on {number}" else "text"
            content.append(
                {
                    "page_idx": number - 1,
                    "blocks": [{"type": kind, "bbox": [0.1, 0.2, 0.9, 0.3], "content": text}],
                }
            )
            texts.append(text.replace(" ", "  ") if number == unplaced else text)
        output = Path(cmd[cmd.index("--output") + 1])
        output.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output / "x.zip", "w") as bundle:
            numbers = _expand(pages, total)
            ends = [" " if n + 1 in joined and n + 1 in numbers else "\n\n" for n in numbers]
            pieces = [text + end for text, end in zip(texts, ends, strict=True)]
            bundle.writestr("markdown.md", "".join(pieces).strip())
            meta = {"parse_mode": "ocr" if flash == "scan" else "txt", "tier": tier}
            body = {"pages": content, "extensions": {"mineru": meta}}
            if not known and tier == "full" and pages != "all":
                body["pages"] = [{"broken": True}]
            bundle.writestr("structured_content.json", json.dumps(body))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    backend = MinerUBackend(config)
    with (
        patch.object(backend, "_resolve_executable", return_value="mineru-kit"),
        patch("anypdf2md.backends.mineru.installed_version", return_value=None),
        patch("anypdf2md.backends.cli_backend.subprocess.run", side_effect=_run),
    ):
        return backend.convert(pdf).markdown, runs


def _in_order(total: int) -> str:
    return "\n\n".join(f"<!-- page: {n} -->\n\n{SENTENCE} {n}" for n in range(1, total + 1))


@pytest.fixture
def mixed_pdf(tmp_path: Path) -> Path:
    return _pdf(tmp_path / "mixed.pdf", ["plain", "chart", "plain", "plain"])


def test_each_page_goes_to_its_tier_and_back_to_its_place(mixed_pdf: Path) -> None:
    markdown, runs = _convert(mixed_pdf, 4, _config(mineru_tier="basic"))
    assert runs == [("1,3-4", "flash"), ("2", "basic")]
    assert markdown == _in_order(4)


def test_page_refused_after_the_light_tier_is_cut_from_its_output(mixed_pdf: Path) -> None:
    markdown, runs = _convert(mixed_pdf, 4, _config(), flash="table on 4")
    assert runs == [("1,3-4", "flash"), ("2,4", "full")]
    assert markdown == _in_order(4)


def test_page_that_shares_a_paragraph_with_a_refused_one_goes_with_it(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain"] * 6)
    markdown, runs = _convert(pdf, 6, _config(), flash="table on 3", joined=(4,))
    assert runs == [("1-6", "flash"), ("3-4", "full")]
    joined = _in_order(6).replace("\n\n<!-- page: 4 -->\n\n", " ")
    assert markdown == joined


def test_light_tier_runs_again_when_too_many_pages_share_paragraphs(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain"] * 6)
    markdown, runs = _convert(pdf, 6, _config(), flash="table on 3", joined=(2, 3, 4, 5))
    assert runs == [("1-6", "flash"), ("1-2,4-6", "flash"), ("3", "full")]
    for number in range(1, 7):
        assert markdown.count(f"{SENTENCE} {number}") == 1
    places = [markdown.index(f"{SENTENCE} {number}") for number in range(1, 7)]
    assert places == sorted(places)


def test_pdf_with_only_plain_pages_never_loads_the_models(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain", "plain"])
    markdown, runs = _convert(pdf, 2, _config())
    assert runs == [("1-2", "flash")]
    assert markdown == _in_order(2)
    assert MinerUBackend(_config()).preflight(pdf) == []


@pytest.mark.parametrize("flash", ["fails", "scan"])
def test_full_tier_reads_everything_when_the_light_one_cannot(mixed_pdf: Path, flash: str) -> None:
    markdown, runs = _convert(mixed_pdf, 4, _config(), flash=flash)
    assert runs == [("1,3-4", "flash"), ("all", "full")]
    assert markdown == _in_order(4)


def test_pages_of_unknown_position_are_never_put_out_of_order(mixed_pdf: Path) -> None:
    markdown, runs = _convert(mixed_pdf, 4, _config(), known=False)
    assert runs[-1] == ("all", "full")
    assert markdown == _in_order(4)


def test_light_tier_is_not_used_when_off_or_for_few_pages(tmp_path: Path, mixed_pdf: Path) -> None:
    config = _config(mineru_fast_plain_pages=False)
    assert _convert(mixed_pdf, 4, config)[1] == [("all", "full")]
    charts = _pdf(tmp_path / "charts.pdf", ["plain", "chart", "chart"])
    assert _convert(charts, 3, _config())[1] == [("all", "full")]


@pytest.mark.parametrize(
    ("gpu", "memory_gb", "is_used"),
    [(True, 32, False), (None, 32, False), (False, 32, True), (True, 4, True), (None, 4, True)],
)
def test_automatic_choice_needs_a_slow_or_small_computer(
    mixed_pdf: Path, gpu: bool | None, memory_gb: int, is_used: bool
) -> None:
    memory = SimpleNamespace(total=memory_gb * 1024**3, available=memory_gb * 1024**3)
    with (
        patch("anypdf2md.backends.mineru.has_usable_gpu", return_value=gpu),
        patch("anypdf2md.backends.memory_plan.psutil.virtual_memory", return_value=memory),
    ):
        markdown, runs = _convert(mixed_pdf, 4, ConversionConfig())
    assert (runs[0] == ("1,3-4", "flash")) == is_used
    assert markdown == _in_order(4)


@pytest.mark.parametrize(
    ("gpu", "configured", "tier"),
    [
        (True, "", "full"),
        (False, "", "basic"),
        (None, "", "basic"),
        (False, "standard", "standard"),
        (True, "basic", "basic"),
    ],
)
def test_slow_models_are_not_used_without_a_gpu(
    mixed_pdf: Path, gpu: bool | None, configured: str, tier: str
) -> None:
    config = _config(mineru_tier=configured, mineru_fast_plain_pages=False)
    with patch("anypdf2md.backends.mineru.has_usable_gpu", return_value=gpu):
        assert _convert(mixed_pdf, 4, config)[1] == [("all", tier)]


def test_page_that_is_not_found_in_the_markdown_never_moves(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain", "chart", "plain", "plain", "chart", "plain"])
    markdown, runs = _convert(pdf, 6, _config(), unplaced=5)
    assert runs == [("1,3-4,6", "flash"), ("2,5", "full"), ("all", "full")]
    numbers = [int(line[-1]) for line in markdown.splitlines() if line.startswith("The")]
    assert numbers == [1, 2, 3, 4, 5, 6]


def test_pages_are_counted_even_when_pypdf_cannot_open_the_file(mixed_pdf: Path) -> None:
    with patch("anypdf2md.backends.common.PdfReader", side_effect=ValueError("encrypted")):
        markdown, _ = _convert(mixed_pdf, 4, _config())
    assert markdown == _in_order(4)


def test_refused_output_that_stays_on_the_disk_is_not_used(mixed_pdf: Path) -> None:
    with patch("shutil.rmtree"):
        markdown, _ = _convert(mixed_pdf, 4, _config(), flash="table on 4")
        assert markdown == _in_order(4)
        markdown, _ = _convert(mixed_pdf, 4, _config(), flash="scan")
    assert markdown == _in_order(4)


def test_light_tier_runs_at_most_twice(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain"] * 12)
    everything_joined = tuple(range(2, 13))
    with patch("anypdf2md.backends.mineru.plain_pages", side_effect=_all_but_the_last):
        # All pages at once, whatever the memory of the computer
        config = _config(pages_per_chunk=0)
        markdown, runs = _convert(pdf, 12, config, joined=everything_joined)
    assert runs == [("1-12", "flash"), ("1-11", "flash"), ("all", "full")]
    assert markdown.count(SENTENCE) == 12


def _all_but_the_last(blocks: list[Block], *_args: object) -> list[int]:
    return sorted({block.page for block in blocks})[:-1]


def test_text_layer_is_read_once_for_all_parts(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain", "chart"] * 10)
    with patch(
        "anypdf2md.backends.text_layer._text_lines", side_effect=lambda _page: []
    ) as text_lines:
        _, runs = _convert(pdf, 20, _config(pages_per_chunk=2))
    assert len(runs) == 6
    assert text_lines.call_count == 20
