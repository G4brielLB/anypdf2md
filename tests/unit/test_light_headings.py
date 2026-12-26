"""The light tier marks too many headings: only clear mistakes are changed, never the words."""

from __future__ import annotations

import pytest

from anypdf2md.backends.light_headings import repair_headings

BODY = "The court shall review the facts of the case."


@pytest.mark.parametrize(
    "heading",
    [
        "of the Federal Court in such cases:",
        "1. the summons of the defendant,",
        "10.6.2. fines applied by the administration; and;",
        "“Art. 14. Without prejudice to the penalties",
        "“(...)",
        "In this sense, the decision of the court:",
        "13.3.1. In this case, the articles 138 and 139 of the same law also apply.",
        "Institutional Review Board Statement: Not applicable.",
        "This is also what was decided by the Supre-",
        "6. In this case it is up to the Federal Court to say if the act of the city is void",
    ],
)
def test_piece_of_a_sentence_is_not_a_heading(heading: str) -> None:
    assert repair_headings(f"## {heading}\n\n{BODY}") == f"{heading}\n\n{BODY}"


@pytest.mark.parametrize(
    "heading",
    [
        "## 2.1. Data collection and analysis.",
        "## e. Freedom of Work",
        "## Conclusions.",
        "## “Quoted” title of a section",
        "## The new law of the land: notes on how all of us built its ideas and put it to use",
        "## The old model of teaching: the empire of the “Primer”",
        "## 12. CLAIMS OF THE PLAINTIFF AND OF ALL THE OTHER PARTIES IN THE CASE:",
        "# why the title of the document may be anything, even this.",
    ],
)
def test_real_heading_is_kept(heading: str) -> None:
    assert repair_headings(f"{heading}\n\n{BODY}") == f"{heading}\n\n{BODY}"


@pytest.mark.parametrize(
    ("text", "title"),
    [
        ("**3) Conclusion**", "3) Conclusion"),
        ("<strong><u>2.1 Scope of the appeal</u></strong>", "2.1 Scope of the appeal"),
        ("IV. DECISION", "IV. DECISION"),
    ],
)
def test_numbered_title_becomes_a_heading(text: str, title: str) -> None:
    assert repair_headings(f"{BODY}\n\n{text}\n\n{BODY}") == f"{BODY}\n\n## {title}\n\n{BODY}"


@pytest.mark.parametrize(
    "markdown",
    [
        "**This sentence is bold**",
        "JOHN DOE",
        "3) Conclusion",
        "**2. The appeal is denied.**",
        "**1. The increase of the leaf content, of the length and of the width of an ear, of**",
        "**1. John Doe**\n\n**2. Jane Doe**",
        "1. JOHN DOE\n\n2. JANE DOE\n\n3. DOE LTD",
        "**1.** The summons of the **defendant**",
    ],
)
def test_other_texts_stay_as_they_are(markdown: str) -> None:
    assert repair_headings(f"{BODY}\n\n{markdown}\n\n{BODY}") == f"{BODY}\n\n{markdown}\n\n{BODY}"


def test_header_of_the_pages_is_not_a_heading_on_some_of_them() -> None:
    pages = ["**CITY HALL**", "## CITY HALL", "**CITY HALL**"]
    fixed = ["**CITY HALL**", "CITY HALL", "**CITY HALL**"]
    assert repair_headings("\n\n".join(pages)) == "\n\n".join(fixed)
