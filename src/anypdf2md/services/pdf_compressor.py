"""Lossless PDF compression using pure-Python pypdf before copying into the vault."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from pypdf import PdfReader, PdfWriter


class PypdfCompressor:
    """Compresses a PDF by deduplicating objects and deflating content streams.

    If compression fails or does not reduce file size, falls back to copying the original
    file untouched so content integrity is always preserved.
    """

    def compress(self, source_pdf: Path, destination_pdf: Path) -> tuple[int, int]:
        destination_pdf.parent.mkdir(parents=True, exist_ok=True)
        original_size = source_pdf.stat().st_size

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=destination_pdf.parent,
                suffix=".pdf",
                delete=False,
            ) as tmp:
                tmp_path = Path(tmp.name)

            reader = PdfReader(str(source_pdf))
            writer = PdfWriter()
            writer.append(reader)
            for page in writer.pages:
                page.compress_content_streams()
            writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)

            with tmp_path.open("wb") as fh:
                writer.write(fh)

            compressed_size = tmp_path.stat().st_size
            if 0 < compressed_size < original_size:
                tmp_path.replace(destination_pdf)
                return original_size, compressed_size

            tmp_path.unlink(missing_ok=True)
            shutil.copy2(source_pdf, destination_pdf)
            return original_size, original_size
        except Exception:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            shutil.copy2(source_pdf, destination_pdf)
            return original_size, original_size
