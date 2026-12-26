"""One format for author names: "Family, Given", the same that CrossRef gives."""

from __future__ import annotations

import re

# "J.", "J.-P.", "R.T.", or "JP"
_INITIALS_RE = re.compile(r"(?:[A-ZÀ-ÖØ-Þ]\.-?)+|[A-ZÀ-ÖØ-Þ]{1,2}")
# These come after the family name or belong to it, so the last word alone is not the family name
_NAME_ENDINGS = frozenset(
    {"jr", "sr", "ii", "iii", "iv", "filho", "júnior", "junior", "neto", "sobrinho"}
)

# "Texas Instruments" and "Banco Central" have the shape of a person's name
_INSTITUTION_WORDS = frozenset(
    """
    agency association bank board bureau center centre college commission committee company
    consortium corporation council department foundation government group inc institute instruments
    laboratories laboratory labs ltd ministry office organization press project research school
    society systems team technologies technology university
    agência associação banco câmara centro comissão comitê companhia conselho departamento editora
    empresa escola faculdade federal fundação governo grupo instituto laboratório ministério
    prefeitura projeto secretaria senado sociedade superior supremo tribunal universidade
    """.split()  # noqa: SIM905
)
# Account names that a word processor writes in the author field
_ACCOUNT_NAMES = frozenset(
    {"admin", "administrador", "administrator", "author", "autor", "user", "usuario", "usuário"}
)


def split_authors(raw: str) -> list[str]:
    """Split the author field of a PDF, where a comma may be inside a name or between names."""
    separator = r";|\s+(?:and|&)\s+"
    if ";" not in raw and not _has_inverted_names(raw, separator):
        separator = r",|\s+(?:and|&)\s+"
    parts = re.split(separator, raw, flags=re.IGNORECASE)
    names = [name for part in parts if (name := part.strip(" ,"))]
    return [name for name in names if name.casefold() not in _ACCOUNT_NAMES]


def family_name_first(authors: list[str]) -> list[str]:
    """Write every name as "Family, Given", or keep the list when any split would be a guess.

    "Gabriel García Márquez" and "Maria Silva Santos" have the same shape, but the family name is
    two words in the first and usually one in the second.
    """
    inverted = [_invert(name) for name in authors]
    return [name for name in inverted if name] if all(inverted) else authors


def _has_inverted_names(raw: str, separator: str) -> bool:
    """Whether each name is like "Wang, Liqiong", with one word before its only comma."""
    names = re.split(separator, raw, flags=re.IGNORECASE)
    pieces = [[piece.strip() for piece in name.split(",")] for name in names]
    return all(len(p) == 2 and all(p) and " " not in p[0] for p in pieces) and all(
        " " not in p[1] or _INITIALS_RE.fullmatch(p[1].split()[-1]) for p in pieces
    )


def _invert(name: str) -> str:
    if "," in name:
        return name
    words = name.split()
    if len(words) < 2 or any(w.casefold().strip(".") in _INSTITUTION_WORDS for w in words):
        return ""
    *given, family = words
    full_given_names = [word for word in given if not _INITIALS_RE.fullmatch(word)]
    is_family_name = (
        family[0].isupper()
        and not _INITIALS_RE.fullmatch(family)
        and family.lower().strip(".") not in _NAME_ENDINGS
    )
    if len(full_given_names) > 1 or not is_family_name or not name[0].isupper():
        return ""
    return f"{family}, {' '.join(given)}"
