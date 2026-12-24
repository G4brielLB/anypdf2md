"""Typer CLI entrypoint for anypdf2md."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table as RichTable

from anypdf2md import __version__
from anypdf2md.backends.registry import BackendNotAvailableError, create_default_registry
from anypdf2md.config.settings import AppConfig, NoteMode, PdfAction, load_config
from anypdf2md.domain.models import IssueSeverity
from anypdf2md.llm import (
    LlmConnectionError,
    OpenAICompatibleClient,
    PrivacyViolationError,
)
from anypdf2md.services.factory import build_pipeline
from anypdf2md.services.pipeline import ConversionPipeline
from anypdf2md.ui import run_ui_server

app = typer.Typer(
    name="anypdf2md",
    help="Local-first PDF to Markdown and HTML converter for LLMs, agents, and Obsidian.",
    no_args_is_help=True,
)
config_app = typer.Typer(help="Inspect active configuration.")
llm_app = typer.Typer(help="Check and test the LLM server connection.")
app.add_typer(config_app, name="config")
app.add_typer(llm_app, name="llm")

console = Console()


def _build_pipeline(
    config: AppConfig,
    backend_override: str | None = None,
    *,
    mode: NoteMode | None = None,
) -> ConversionPipeline:
    return build_pipeline(
        config,
        backend_override=backend_override,
        mode=mode,
        on_progress=lambda msg: console.print(f"  [dim]{msg}[/dim]"),
    )


@app.callback(invoke_without_command=True)
def main(
    version: Annotated[
        bool,
        typer.Option("--version", "-v", help="Show anypdf2md version and exit."),
    ] = False,
) -> None:
    if version:
        console.print(f"anypdf2md {__version__}")
        raise typer.Exit()


@app.command()
def convert(
    pdf: Annotated[Path, typer.Argument(help="Path to the input PDF file.")],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Override output root directory."),
    ] = None,
    backend: Annotated[
        str | None,
        typer.Option(
            "--backend", "-b", help="Override PDF backend (e.g., docling, mineru, marker)."
        ),
    ] = None,
    config_file: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Path to TOML configuration file."),
    ] = None,
    citekey: Annotated[
        str | None,
        typer.Option("--citekey", help="Explicit citekey override."),
    ] = None,
    pdf_action: Annotated[
        PdfAction | None,
        typer.Option("--pdf-action", help="Override source PDF handling: copy | symlink | none."),
    ] = None,
    no_compress: Annotated[
        bool,
        typer.Option("--no-compress", help="Disable lossless PDF compression when copying."),
    ] = False,
    html: Annotated[
        bool | None,
        typer.Option("--html/--no-html", help="Also export a semantic standalone <citekey>.html."),
    ] = None,
    fetch_doi: Annotated[
        bool | None,
        typer.Option(
            "--fetch-doi/--no-fetch-doi",
            help="Toggle optional fail-safe CrossRef DOI metadata enrichment.",
        ),
    ] = None,
    review: Annotated[
        bool | None,
        typer.Option(
            "--review/--no-review",
            help="Run optional vision LLM review on flagged pages (LM Studio, Ollama, ...).",
        ),
    ] = None,
    llm_model: Annotated[
        str | None,
        typer.Option("--llm-model", help="Override LLM model id (empty = auto-detect)."),
    ] = None,
    leitura: Annotated[
        bool | None,
        typer.Option(
            "--leitura/--no-leitura",
            "--reading/--no-reading",
            help=(
                "Use full Obsidian Leituras note template and target vault_path/articles_subdir. "
                "When disabled, outputs a clean reference article without reading-diary sections."
            ),
        ),
    ] = None,
) -> None:
    """Convert a single PDF into Markdown (clean document or Obsidian reading note)."""
    try:
        cfg = load_config(config_file)
        if pdf_action is not None:
            cfg.conversion.pdf_action = pdf_action
        if no_compress:
            cfg.conversion.compress_pdf = False
        if html is not None:
            cfg.conversion.export_html = html
        if fetch_doi is not None:
            cfg.metadata.fetch_doi = fetch_doi
        if review is not None:
            cfg.llm.enabled = review
        if llm_model is not None:
            cfg.llm.model = llm_model

        if leitura is True:
            mode = NoteMode.READING
        elif leitura is False:
            mode = NoteMode.ARTICLE
        else:
            mode = cfg.conversion.default_mode

        pipeline = _build_pipeline(cfg, backend_override=backend, mode=mode)
        result = pipeline.run(
            pdf,
            output_root=output,
            review=cfg.llm.enabled,
            export_html=cfg.conversion.export_html,
            citekey_override=citekey,
        )
    except (
        FileNotFoundError,
        BackendNotAvailableError,
        KeyError,
        ValueError,
        PrivacyViolationError,
        LlmConnectionError,
    ) as exc:
        console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(f"[green]Converted[/green] [bold]{pdf.name}[/bold] -> {result.output_dir}")
    console.print(
        f"  backend={result.document.backend_name} | pages={result.document.page_count} | "
        f"tables={len(result.document.tables)} | figures={len(result.document.figures)} | "
        f"time={result.document.elapsed_seconds:.2f}s"
    )
    if result.pdf_original_bytes > 0 and result.pdf_final_bytes > 0:
        saved_pct = (
            (result.pdf_original_bytes - result.pdf_final_bytes) / result.pdf_original_bytes * 100.0
        )
        console.print(
            f"  pdf={result.pdf_original_bytes / 1024:.1f} KB -> "
            f"{result.pdf_final_bytes / 1024:.1f} KB ({saved_pct:.1f}% saved)"
        )
    err_n = sum(1 for i in result.issues if i.severity == IssueSeverity.ERROR)
    warn_n = sum(1 for i in result.issues if i.severity == IssueSeverity.WARNING)
    info_n = sum(1 for i in result.issues if i.severity == IssueSeverity.INFO)
    console.print(f"  issues: {err_n} error(s), {warn_n} warning(s), {info_n} info")
    if result.reviewed_by_llm:
        console.print(f"  review: {len(result.review_edits)} surgical edit(s) applied")
    console.print(f"  note:   {result.note_path}")
    if result.html_path is not None:
        console.print(f"  html:   {result.html_path}")
    console.print(f"  report: {result.report_path}")


@app.command()
def backends(
    config_file: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Path to TOML configuration file."),
    ] = None,
) -> None:
    """List registered PDF conversion backends and their installation status."""
    cfg = load_config(config_file)
    registry = create_default_registry()

    table = RichTable(title="Registered PDF Backends")
    table.add_column("Backend", style="bold")
    table.add_column("Available")
    table.add_column("Default")

    for name in registry.list_names():
        instance = registry.get(name, cfg.conversion)
        avail = "[green]yes[/green]" if instance.is_available() else "[yellow]no[/yellow]"
        is_default = "yes" if name == cfg.conversion.backend.lower() else ""
        table.add_row(name, avail, is_default)

    console.print(table)


@app.command()
def compare(
    pdfs: Annotated[list[Path], typer.Argument(help="One or more PDF files to benchmark.")],
    backends_csv: Annotated[
        str,
        typer.Option("--backends", "-b", help="Comma-separated backend names to compare."),
    ] = "docling",
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", "-o", help="Optional folder to dump Markdown outputs."),
    ] = None,
    config_file: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Path to TOML configuration file."),
    ] = None,
) -> None:
    """Compare multiple PDF backends side-by-side on the same sample PDFs."""
    cfg = load_config(config_file)
    registry = create_default_registry()
    backend_names = [b.strip() for b in backends_csv.split(",") if b.strip()]

    table = RichTable(title="Backend Comparison")
    table.add_column("PDF", overflow="fold")
    table.add_column("Backend", style="bold")
    table.add_column("Time (s)", justify="right")
    table.add_column("Pages", justify="right")
    table.add_column("Chars", justify="right")
    table.add_column("Sections", justify="right")
    table.add_column("Tables", justify="right")
    table.add_column("Figures", justify="right")
    table.add_column("Warnings", justify="right")

    for pdf_path in pdfs:
        resolved = pdf_path.expanduser().resolve()
        for name in backend_names:
            try:
                backend_inst = registry.get(name, cfg.conversion)
                if not backend_inst.is_available():
                    table.add_row(resolved.name, name, "N/A", "-", "-", "-", "-", "-", "missing")
                    continue
                doc = backend_inst.convert(resolved)
                if output_dir is not None:
                    dump_dir = output_dir / name
                    dump_dir.mkdir(parents=True, exist_ok=True)
                    (dump_dir / f"{resolved.stem}.md").write_text(doc.markdown, encoding="utf-8")
                table.add_row(
                    resolved.name,
                    name,
                    f"{doc.elapsed_seconds:.2f}",
                    str(doc.page_count),
                    str(len(doc.markdown)),
                    str(len(doc.sections)),
                    str(len(doc.tables)),
                    str(len(doc.figures)),
                    str(len(doc.warnings)),
                )
            except Exception as exc:
                table.add_row(resolved.name, name, "ERR", "-", "-", "-", "-", "-", str(exc)[:40])

    console.print(table)


@app.command()
def ui(
    port: Annotated[
        int,
        typer.Option("--port", "-p", help="Local port for the Web UI server."),
    ] = 8765,
    no_browser: Annotated[
        bool,
        typer.Option("--no-browser", help="Do not automatically open the browser tab."),
    ] = False,
    config_file: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Path to TOML configuration file."),
    ] = None,
) -> None:
    """Launch the 100% local drag-and-drop Web UI at http://127.0.0.1:<port>."""
    console.print(f"[green]Starting anypdf2md local UI[/green] at http://127.0.0.1:{port}")
    console.print("[dim]Press Ctrl+C to stop.[/dim]")
    run_ui_server(
        host="127.0.0.1",
        port=port,
        config_path=config_file,
        open_browser=not no_browser,
    )


@config_app.command("show")
def config_show(
    config_file: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Path to TOML configuration file."),
    ] = None,
) -> None:
    """Print the resolved configuration as JSON."""
    cfg = load_config(config_file)
    console.print_json(cfg.model_dump_json(indent=2))


@llm_app.command("check")
def llm_check(
    config_file: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Path to TOML configuration file."),
    ] = None,
) -> None:
    """Verify LLM server connectivity, privacy guard, and selected model."""
    cfg = load_config(config_file)
    client = OpenAICompatibleClient(cfg.llm)
    try:
        client.ensure_privacy()
        models = client.discover_models()
        active = client.resolve_model()
    except (PrivacyViolationError, LlmConnectionError) as exc:
        console.print(f"[red]LLM check failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    loaded = [m.id for m in models if m.loaded]
    console.print(f"[green]LLM server reachable[/green] at {cfg.llm.base_url}")
    if client.is_remote:
        console.print("  [yellow]external API: --review sends flagged pages to it[/yellow]")
    console.print(f"  loaded in RAM:  {', '.join(loaded) if loaded else '(none or unknown)'}")
    console.print(f"  available:      {len(models)} model(s)")
    console.print(f"  selected model: [bold]{active}[/bold]")
