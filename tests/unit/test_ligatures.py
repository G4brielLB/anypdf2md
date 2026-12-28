"""A PDF can show a ligature, such as "fi", and store another letter for it."""

from __future__ import annotations

from pathlib import Path

import pypdf
import pytest

from anypdf2md.backends.ligatures import with_right_ligatures
from anypdf2md.backends.text_layer import TextLayers, join_words

_NAMES = "/fi /ff /f_l /f_f_i.alt"
_WRONG = "<21> <0079>\n<22> <004F>\n<23> <0049>\n<24> <004E>"
_RIGHT = "<21> <00660069>\n<22> <FB00>\n<23> <0066006C>\n<24> <006600660069>"


def _pdf(path: Path, letters: str, names: str = _NAMES) -> Path:
    """Write "de", a ligature of a second font, and "ned" beside each other."""
    cmap = (
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        "1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
        "1 beginbfrange\n<41> <43> <0041>\nendbfrange\n"
        f"4 beginbfchar\n{letters}\nendbfchar\nendcmap\nend\nend\n"
    )
    content = "BT /F1 12 Tf 50 700 Td (de) Tj /F2 12 Tf (!) Tj /F1 12 Tf (ned) Tj ET"
    stream = "<< /Length {} >>\nstream\n{}\nendstream"
    widths = " ".join(["500"] * 4)
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>",
        stream.format(len(content), content),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman /FirstChar 33 /LastChar 36 "
        f"/Widths [{widths}] /ToUnicode 7 0 R "
        f"/Encoding << /Type /Encoding /Differences [33 {names}] >> >>",
        stream.format(len(cmap), cmap),
    ]
    body, offsets = "%PDF-1.4\n", []
    for number, item in enumerate(objects, start=1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n{item}\nendobj\n"
    xref = "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    path.write_text(
        f"{body}xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{xref}"
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{len(body)}\n%%EOF\n",
        encoding="latin-1",
    )
    return path


def _text(path: Path) -> str:
    return " ".join(line.text for line in join_words(TextLayers(path).lines[1]))


def test_wrong_ligatures_are_read_right_from_a_copy(tmp_path: Path) -> None:
    source = _pdf(tmp_path / "paper.pdf", _WRONG)
    before = source.read_bytes()
    assert _text(source) == "deyned"

    with with_right_ligatures(source) as readable:
        assert readable != source
        assert readable.name == source.name
        assert _text(readable) == "defined"
        font = pypdf.PdfReader(readable).pages[0]["/Resources"]["/Font"]["/F2"]  # type: ignore[index]
        letters = font["/ToUnicode"].get_data().decode()
        copy = readable

    for row in ("<21> <00660069>", "<22> <00660066>", "<23> <0066006C>", "<24> <006600660069>"):
        assert row in letters
    assert "<43> <0043>" in letters  # The other letters stay
    assert not copy.exists()
    assert source.read_bytes() == before


@pytest.mark.parametrize(("letters", "names"), [(_RIGHT, _NAMES), (_WRONG, "/a /b /c /d")])
def test_other_pdfs_are_used_as_they_are(tmp_path: Path, letters: str, names: str) -> None:
    source = _pdf(tmp_path / "paper.pdf", letters, names)
    with with_right_ligatures(source) as readable:
        assert readable == source


def test_a_file_that_cannot_be_read_is_left_to_the_converter(tmp_path: Path) -> None:
    source = tmp_path / "broken.pdf"
    source.write_bytes(b"not a pdf")
    with with_right_ligatures(source) as readable:
        assert readable == source
