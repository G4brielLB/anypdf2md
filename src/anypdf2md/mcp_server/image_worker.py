"""Prepares one image in its own process: `python -m anypdf2md.mcp_server.image_worker`."""

from __future__ import annotations

import base64
import io
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from anypdf2md.mcp_server.child_process import connect_to_parent
from anypdf2md.pdf_pages import render

_JPEG_QUALITIES = (85, 70)
_SHRINK = 0.75


def main() -> None:
    request, send = connect_to_parent()
    try:
        side = int(request["max_side"])
        page = request.get("page")
        path = Path(request["path"])
        image = _open_figure(path) if page is None else _render_page(path, int(page), side)
        image.thumbnail((side, side))
        data, kind = encode(image, int(request["max_bytes"]))
    except Exception as exc:
        send({"type": "failed", "message": str(exc) or type(exc).__name__})
    else:
        send({"type": "image", "format": kind, "data": base64.b64encode(data).decode()})


def encode(image: Image.Image, max_bytes: int) -> tuple[bytes, str]:
    """Return a PNG when it fits, because it keeps small text sharp; otherwise a smaller JPEG."""
    data = _save(image, "png")
    if len(data) <= max_bytes:
        return data, "png"
    while True:
        for quality in _JPEG_QUALITIES:
            data = _save(image, "jpeg", quality=quality)
            if len(data) <= max_bytes or min(image.size) < 50:
                return data, "jpeg"
        image = image.resize([max(int(side * _SHRINK), 1) for side in image.size])


def _render_page(pdf_path: Path, page_number: int, side: int) -> Image.Image:
    with pdfium.PdfDocument(pdf_path) as pdf:
        page = pdf[page_number - 1]
        return render(page, side / max(*page.get_size(), 1.0))


def _open_figure(path: Path) -> Image.Image:
    with Image.open(path) as image:
        return image.convert("RGB")


def _save(image: Image.Image, kind: str, **options: int) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=kind, optimize=True, **options)
    return buffer.getvalue()


if __name__ == "__main__":
    main()
