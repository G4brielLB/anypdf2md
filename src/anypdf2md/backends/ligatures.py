"""Corrects PDFs that show a ligature, such as "fi", and store another letter for it.

A PDF saved again by another program can keep the right drawing with the wrong text, so "defining"
is read as "deyning". The name of the drawing in the font, such as "f_i", still tells the letters.
"""

from __future__ import annotations

import re
import tempfile
import unicodedata
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject, StreamObject

_COMPACT_NAMES = frozenset({"ff", "fi", "fl", "ffi", "ffl"})
_MAX_DEPTH = 4
_MAX_CODE = 0xFF  # Fonts with glyph names use one byte for each letter
_MAX_ENTRIES = 100  # Limit of the format for each group of a map
_SECTION_RE = re.compile(r"beginbf(char|range)(.*?)endbf\1", re.DOTALL)
_CHAR_RE = re.compile(r"<([0-9A-Fa-f\s]+)>\s*<([0-9A-Fa-f\s]*)>")
_RANGE_RE = re.compile(
    r"<([0-9A-Fa-f\s]+)>\s*<([0-9A-Fa-f\s]+)>\s*(?:<([0-9A-Fa-f\s]*)>|\[([^\]]*)\])"
)
_HEX_RE = re.compile(r"<([0-9A-Fa-f\s]*)>")
_MAP_START = """/CIDInit /ProcSet findresource begin
12 dict begin
begincmap
/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def
/CMapName /Adobe-Identity-UCS def
/CMapType 2 def
1 begincodespacerange
<00> <FF>
endcodespacerange
"""
_MAP_END = "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"


@contextmanager
def with_right_ligatures(pdf_path: Path) -> Iterator[Path]:
    """Give the PDF itself, or a temporary copy with the same name when it has wrong ligatures."""
    with tempfile.TemporaryDirectory(prefix="anypdf2md_ligatures_") as folder:
        copy = Path(folder) / pdf_path.name
        try:
            is_repaired = _write_repaired(pdf_path, copy)
        except Exception:  # Only an improvement: the converter still reads the PDF as it is
            is_repaired = False
        yield copy if is_repaired else pdf_path


def _write_repaired(source: Path, destination: Path) -> bool:
    with PdfReader(source) as reader:
        if reader.is_encrypted or not any(_right_map(font) for font in _fonts(reader)):
            return False
    writer = PdfWriter(clone_from=source)
    for font in _fonts(writer):
        if letters := _right_map(font):
            stream = StreamObject()
            stream.set_data(_write_map(letters))
            font[NameObject("/ToUnicode")] = writer._add_object(stream)
    writer.write(destination)
    return True


def _fonts(pdf: PdfReader | PdfWriter) -> Iterator[DictionaryObject]:
    """Yield each font of the pages, and of the drawings inside them, once."""
    seen: set[int] = set()
    for page in pdf.pages:
        yield from _resource_fonts(page.get("/Resources"), seen, 0)


def _resource_fonts(resources: Any, seen: set[int], depth: int) -> Iterator[DictionaryObject]:
    resources = _resolved(resources)
    if not isinstance(resources, DictionaryObject) or id(resources) in seen or depth > _MAX_DEPTH:
        return
    seen.add(id(resources))
    fonts = _resolved(resources.get("/Font"))
    for item in fonts.values() if isinstance(fonts, DictionaryObject) else ():
        font = _resolved(item)
        if isinstance(font, DictionaryObject) and id(font) not in seen:
            seen.add(id(font))
            yield font
    drawings = _resolved(resources.get("/XObject"))
    for item in drawings.values() if isinstance(drawings, DictionaryObject) else ():
        drawing = _resolved(item)
        if isinstance(drawing, DictionaryObject) and drawing.get("/Subtype") == "/Form":
            yield from _resource_fonts(drawing.get("/Resources"), seen, depth + 1)


def _resolved(item: Any) -> Any:
    return item.get_object() if hasattr(item, "get_object") else item


def _right_map(font: DictionaryObject) -> dict[int, str]:
    """Return the letters of each code of a font, or nothing when its ligatures are right."""
    encoding, stream = _resolved(font.get("/Encoding")), _resolved(font.get("/ToUnicode"))
    if not isinstance(encoding, DictionaryObject) or not isinstance(stream, StreamObject):
        return {}
    ligatures = _named_ligatures(_resolved(encoding.get("/Differences")) or [])
    if not ligatures:
        return {}
    letters = _read_map(stream.get_data().decode("latin-1"))
    wrong = {
        code: text
        for code, text in ligatures.items()
        if unicodedata.normalize("NFKC", letters.get(code, "")) != text
    }
    return {**letters, **wrong} if wrong else {}


def _named_ligatures(differences: Any) -> dict[int, str]:
    """Read `[33 /f_i /f_f]`, where each name takes the code after the one before it."""
    found: dict[int, str] = {}
    code = 0
    for raw in differences:
        item = _resolved(raw)
        if isinstance(item, int):
            code = int(item)
            continue
        if letters := _ligature(str(item).removeprefix("/")):
            found[code] = letters
        code += 1
    return found


def _ligature(name: str) -> str:
    base = name.split(".")[0]  # "f_i.alt" is another drawing of the same letters
    parts = base.split("_")
    if base in _COMPACT_NAMES:
        return base
    is_ligature = len(parts) > 1 and all(len(x) == 1 and x.isascii() and x.isalpha() for x in parts)
    return "".join(parts) if is_ligature else ""


def _read_map(source: str) -> dict[int, str]:
    letters: dict[int, str] = {}
    for kind, body in _SECTION_RE.findall(source):
        if kind == "char":
            letters.update({int(code, 16): _decoded(text) for code, text in _CHAR_RE.findall(body)})
            continue
        for first, last, start, listed in _RANGE_RE.findall(body):
            codes = range(int(first, 16), min(int(last, 16), _MAX_CODE) + 1)
            if listed:
                letters.update(zip(codes, map(_decoded, _HEX_RE.findall(listed)), strict=False))
            elif text := _decoded(start):
                letters.update(
                    {code: text[:-1] + chr(ord(text[-1]) + i) for i, code in enumerate(codes)}
                )
    return letters


def _write_map(letters: Mapping[int, str]) -> bytes:
    rows = [
        f"<{code:02X}> <{text.encode('utf-16-be').hex().upper()}>"
        for code, text in sorted(letters.items())
        if text and 0 <= code <= _MAX_CODE
    ]
    groups = [rows[i : i + _MAX_ENTRIES] for i in range(0, len(rows), _MAX_ENTRIES)]
    body = "".join(
        f"{len(group)} beginbfchar\n" + "\n".join(group) + "\nendbfchar\n" for group in groups
    )
    return (_MAP_START + body + _MAP_END).encode("ascii")


def _decoded(digits: str) -> str:
    return bytes.fromhex("".join(digits.split())).decode("utf-16-be")
