"""An approximate search never offers another amount, date, or article."""

from __future__ import annotations

import pytest

from anypdf2md.mcp_server.search import search
from anypdf2md.page_markers import PageText


@pytest.mark.parametrize(
    ("query", "text"),
    [
        ("R$ 1.500,00", "R$ 150.000"),
        ("R$ 1.000.000", "R$ 10.000,00"),
        ("11/1/2024", "1/11/2024"),
        ("1.500,00", "R$ 11.500,00"),
        ("R$ 1.500.000,00", "R$ 150.000.000"),
    ],
)
def test_other_number_is_not_found(query: str, text: str) -> None:
    hits = search([PageText(1, f"The value is {text} here")], query).hits
    assert not any(hit.whole_word for hit in hits)


@pytest.mark.parametrize(
    ("query", "text"),
    [
        ("12345678900", "123.456.789-00"),
        ("123.456.789-00", "12345678900"),
        ("R$1.500,00", "R$ 1.500,00"),
        ("8.078/90", "Lei 8078/90"),
        ("8078/90", "Lei 8.078/90"),
        ("Lei 10.406/2002", "Lei 10406/2002"),
        ("R$ 1.500,00", "R$ 1500,00"),
        ("R$ 1500,00", "R$ 1.500,00"),
        ("OAB/SP 123.456", "OAB/SP 123456"),
        ("123.456.789-00", "123456789-00"),
        ("12.345.678/0001-90", "12345678/0001-90"),
        ("12.345.678-9", "123456789"),
        ("01310-100", "01310100"),
    ],
)
def test_same_number_is_found_in_another_format(query: str, text: str) -> None:
    assert search([PageText(1, f"The value is {text} here")], query).hits
