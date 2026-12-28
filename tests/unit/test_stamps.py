"""Signatures and stamps that lie over the page, outside its own text."""

from __future__ import annotations

from pathlib import Path

import pytest
from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

from anypdf2md.backends.recovery import MissingContentRecovery
from anypdf2md.pdf_pages import Stamp, stamps

SIGNATURE = "Signed by JANE ROE 2024.05.12 10:30:00"
_FONT = DictionaryObject(
    {
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    }
)
_HIDDEN = 2


def _stream(text: str) -> DecodedStreamObject:
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 10 Tf 5 5 Td ({text}) Tj ET".encode("latin-1"))
    return stream


def _resources() -> DictionaryObject:
    fonts = DictionaryObject({NameObject("/F1"): _FONT})
    return DictionaryObject({NameObject("/Font"): fonts})


def _annotation(
    writer: PdfWriter,
    text: str,
    *,
    subtype: str = "/Stamp",
    is_signed: bool = True,
    flags: int = 4,
    left: int = 50,
) -> DictionaryObject:
    look = _stream(text)
    look.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/BBox"): ArrayObject([FloatObject(x) for x in (0, 0, 240, 20)]),
            NameObject("/Resources"): _resources(),
        }
    )
    rect = (left, 60, left + 240, 80)
    annotation = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject(subtype),
            NameObject("/Rect"): ArrayObject([FloatObject(x) for x in rect]),
            NameObject("/F"): NumberObject(flags),
            NameObject("/AP"): DictionaryObject({NameObject("/N"): writer._add_object(look)}),
        }
    )
    if subtype == "/Widget":
        annotation[NameObject("/FT")] = NameObject("/Sig")
        annotation[NameObject("/T")] = TextStringObject("Signature1")
        if is_signed:
            annotation[NameObject("/V")] = DictionaryObject(
                {NameObject("/Type"): NameObject("/Sig")}
            )
    return annotation


def _pdf(path: Path, *options: dict[str, object], body: str = "Body of the page") -> Path:
    """Write one page with its own text and an annotation for each of the options."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=600, height=800)
    page[NameObject("/Resources")] = _resources()
    page[NameObject("/Contents")] = writer._add_object(_stream(body))
    items = [writer._add_object(_annotation(writer, **x)) for x in options]  # type: ignore[arg-type]
    page[NameObject("/Annots")] = ArrayObject(items)
    fields = [x for x, y in zip(items, options, strict=True) if y.get("subtype") == "/Widget"]
    writer._root_object[NameObject("/AcroForm")] = DictionaryObject(
        {
            NameObject("/Fields"): ArrayObject(fields),
            NameObject("/NeedAppearances"): BooleanObject(False),
        }
    )
    writer.write(path)
    return path


def _recover(pdf: Path, tmp_path: Path, markdown: str = "Body") -> tuple[str, list[str]]:
    recovery = MissingContentRecovery(markdown, [], tmp_path)
    text = recovery.run(pdf, [1], trust_text_layer=False, running_text=False)
    return text, recovery.warnings


def test_signature_is_read_without_the_text_of_the_page(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", {"text": SIGNATURE, "subtype": "/Widget"})
    assert stamps(pdf, [1]) == {1: [Stamp(SIGNATURE, is_signature=True)]}


@pytest.mark.parametrize("subtype", ["/Stamp", "/FreeText"])
def test_stamps_and_text_boxes_are_read_one_by_one(tmp_path: Path, subtype: str) -> None:
    pdf = _pdf(
        tmp_path / "a.pdf",
        {"text": "RECEIVED 12", "subtype": subtype},
        {"text": "Fls. 48", "subtype": subtype, "left": 320},
    )
    assert [x.text for x in stamps(pdf, [1])[1]] == ["RECEIVED 12", "Fls. 48"]


@pytest.mark.parametrize(
    "option",
    [
        {"text": SIGNATURE, "flags": _HIDDEN},
        {"text": SIGNATURE, "subtype": "/Highlight"},
        {"text": "", "subtype": "/Widget", "is_signed": False},
    ],
)
def test_what_is_hidden_unsigned_or_a_marking_is_ignored(
    tmp_path: Path, option: dict[str, object]
) -> None:
    assert stamps(_pdf(tmp_path / "a.pdf", option), [1]) == {}


def test_lost_signature_returns_to_the_text(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", {"text": SIGNATURE, "subtype": "/Widget"})
    text, warnings = _recover(pdf, tmp_path)
    assert text.count(SIGNATURE) == 1
    assert not any("signature" in item for item in warnings)


def test_signature_already_written_is_not_repeated(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", {"text": SIGNATURE, "subtype": "/Widget"})
    text, _ = _recover(pdf, tmp_path, f"Body\n\n{SIGNATURE}")
    assert text.count(SIGNATURE) == 1


def test_signature_without_text_is_reported_once_for_each_page(tmp_path: Path) -> None:
    blank: dict[str, object] = {"text": "", "subtype": "/Widget"}
    _, warnings = _recover(_pdf(tmp_path / "a.pdf", blank, blank), tmp_path)
    assert [item.split(",")[0] for item in warnings if "signature" in item] == [
        "Page 1: 2 digital signatures have no text that can be read"
    ]


def test_reading_the_stamps_does_not_change_the_file(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", {"text": SIGNATURE, "subtype": "/Widget"})
    before = pdf.read_bytes()
    stamps(pdf, [1])
    assert pdf.read_bytes() == before
