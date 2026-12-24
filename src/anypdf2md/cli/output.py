"""How `convert` reports its results: text for people, JSON for scripts and agents."""

from __future__ import annotations

import json
from collections import Counter

from rich.console import Console
from rich.markup import escape

from anypdf2md.domain.models import ConversionResult, IssueSeverity
from anypdf2md.services.outcome import ConversionOutcome, OutcomeStatus


def batch_json(outcomes: list[ConversionOutcome], *, error: str = "") -> str:
    """Serialize a batch. `error` is set only when nothing could be converted at all."""
    failed = sum(outcome.status == OutcomeStatus.ERROR for outcome in outcomes)
    if error or (failed and failed == len(outcomes)):
        status = "error"
    else:
        status = "completed_with_errors" if failed else "done"
    payload = {
        "status": status,
        "error_message": error,
        "results": [outcome.to_dict() for outcome in outcomes],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def print_outcome(
    console: Console, outcome: ConversionOutcome, result: ConversionResult | None
) -> None:
    if result is None:
        console.print(f"[red]Error:[/red] {escape(outcome.error_message)}")
        return

    console.print(
        f"[green]Converted[/green] [bold]{escape(outcome.filename)}[/bold] -> "
        f"{escape(outcome.output_dir)}"
    )
    console.print(
        f"  backend={outcome.backend} | pages={outcome.pages} | tables={outcome.tables} | "
        f"figures={outcome.figures} | time={outcome.elapsed_seconds:.2f}s"
    )
    original, final = result.pdf_original_bytes, result.pdf_final_bytes
    if original > 0 and final > 0:
        console.print(
            f"  pdf={original / 1024:.1f} KB -> {final / 1024:.1f} KB "
            f"({(original - final) / original * 100.0:.1f}% saved)"
        )
    counts = Counter(issue.severity for issue in result.issues)
    console.print(
        f"  issues: {counts[IssueSeverity.ERROR]} error(s), "
        f"{counts[IssueSeverity.WARNING]} warning(s), {counts[IssueSeverity.INFO]} info"
    )
    if result.reviewed_by_llm:
        console.print(f"  review: {outcome.review_edits} surgical edit(s) applied")
    for label, path in (
        ("note", outcome.note_path),
        ("html", outcome.html_path),
        ("report", outcome.report_path),
    ):
        if path:
            console.print(f"  {label + ':':7} {escape(path)}")
