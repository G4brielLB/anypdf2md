"""Regular expressions shared by backends, metadata extractors, and post-processors."""

from __future__ import annotations

import re

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
MATH_RE = re.compile(r"\$\$[\s\S]+?\$\$|(?<!\$)\$[^$\n]+\$(?!\$)")
