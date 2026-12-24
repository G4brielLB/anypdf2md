"""Minimal multipart/form-data parser built on the standard library."""

from __future__ import annotations

from email.parser import BytesParser
from email.policy import default as email_default_policy


def parse_multipart(
    content_type: str, body: bytes
) -> tuple[list[tuple[str, bytes]], dict[str, str]]:
    """Parse multipart/form-data using Python stdlib email parser (no deprecated cgi module)."""
    header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode()
    msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + body)
    files: list[tuple[str, bytes]] = []
    fields: dict[str, str] = {}

    if not msg.is_multipart():
        return files, fields

    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        filename = part.get_filename()
        raw_payload = part.get_payload(decode=True)
        payload = raw_payload if isinstance(raw_payload, bytes) else b""
        if filename:
            files.append((filename, payload))
        else:
            fields[str(name)] = payload.decode("utf-8", errors="replace")

    return files, fields
