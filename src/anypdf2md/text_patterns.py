"""Regular expressions shared by backends, metadata extractors, and post-processors."""

from __future__ import annotations

import re

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
# Publishers link to a page of the paper: "10.3389/fpls.2017.01190/full"
_DOI_PAGE_RE = re.compile(r"/(?:full|abstract|pdf|epdf|html)$", re.IGNORECASE)
YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
# How far the front matter of a paper goes, and where the works it cites begin
_FRONT_LENGTH = 6000
_REFERENCES_RE = re.compile(
    r"^\W*(?:\d+\W+)?(?:references|bibliography|works cited|literature cited|"
    r"referências(?:\s+bibliográficas)?|bibliografia|referencias)\W*$",
    re.IGNORECASE | re.MULTILINE,
)
MATH_RE = re.compile(r"\$\$[\s\S]+?\$\$|(?<!\$)\$[^$\n]+\$(?!\$)")


def front_matter(markdown: str) -> str:
    """Return the opening of a document, without its reference list."""
    front = markdown[:_FRONT_LENGTH]
    references = _REFERENCES_RE.search(front)
    return front[: references.start()] if references else front


def find_own_doi(markdown: str) -> str:
    """Return the DOI printed in the opening. Further down, a DOI is usually of a cited work."""
    match = DOI_RE.search(front_matter(markdown))
    return _DOI_PAGE_RE.sub("", match.group(1).rstrip(".,;)]}")) if match else ""
