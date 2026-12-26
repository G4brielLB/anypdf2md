"""Typer CLI entrypoint for anypdf2md."""

from __future__ import annotations

import sys
from contextlib import nullcontext, redirect_stdout
from functools import partial
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table as RichTable

from anypdf2md import __version__
from anypdf2md.backends.registry import BackendNotAvailableError, create_default_registry
from anypdf2md.cli.output import (
    batch_json,
    hide_pdf_library_warnings,
    print_outcome,
    use_utf8_output,
)
from anypdf2md.config.settings import (
    AppConfig,
    DocumentType,
    NoteMode,
    PdfAction,
    ignored_local_config,
    load_config,
    user_config_path,
)
from anypdf2md.llm import (
    LlmConnectionError,
    OpenAICompatibleClient,
    PrivacyViolationError,
)
from anypdf2md.plugins import PluginError
from anypdf2md.services.batch import collect_pdfs
from anypdf2md.services.factory import build_pipeline
from anypdf2md.services.options import ConversionOptions
from anypdf2md.services.outcome import ConversionOutcome, OutcomeStatus
from anypdf2md.ui import run_ui_server
from anypdf2md.ui.desktop import add_local_tools_to_path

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


def _load_config(config_file: Path | None) -> AppConfig:
    ignored = ignored_local_config() if config_file is None else None
    if ignored is not None:
        Console(stderr=True).print(
            f"[yellow]Note:[/yellow] {escape(ignored.name)} in this folder was not loaded. "
            f"Use --config {escape(ignored.name)} if you trust it, or save your settings in "
            f"{escape(str(user_config_path()))}."
        )
    return load_config(config_file)


def _load_config_or_exit(config_file: Path | None) -> AppConfig:
    try:
        return _load_config(config_file)
    except (OSError, ValueError) as exc:
        console.print(f"[red]Error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=1) from exc


@app.callback(invoke_without_command=True)
def main(
    version: Annotated[
        bool,
        typer.Option("--version", "-v", help="Show anypdf2md version and exit."),
    ] = False,
) -> None:
    use_utf8_output()
    hide_pdf_library_warnings()
    if version:
        console.print(f"anypdf2md {__version__}")
        raise typer.Exit()


@app.command()
def convert(
    pdfs: Annotated[list[Path], typer.Argument(help="PDF files or folders containing PDFs.")],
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
    recursive: Annotated[
        bool,
        typer.Option("--recursive", "-r", help="Also look for PDFs inside subfolders."),
    ] = False,
    document_type: Annotated[
        DocumentType | None,
        typer.Option(
            "--type",
            "-t",
            help="'paper' uses citekeys and DOI; 'general' (reports, books, ...) uses file names.",
        ),
    ] = None,
    page_markers: Annotated[
        bool | None,
        typer.Option(
            "--page-markers/--no-page-markers",
            help="Write '<!-- page: N -->' where each PDF page starts.",
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print one JSON object to stdout; progress goes to stderr."),
    ] = False,
    citekey: Annotated[
        str | None,
        typer.Option("--citekey", help="Explicit citekey override (single PDF only)."),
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
    """Convert PDFs into Markdown (clean documents or Obsidian reading notes)."""
    log = Console(stderr=True) if json_output else console
    options = ConversionOptions(
        backend=backend,
        mode=None if leitura is None else NoteMode.READING if leitura else NoteMode.ARTICLE,
        document_type=document_type,
        page_markers=page_markers,
        pdf_action=pdf_action,
        compress_pdf=False if no_compress else None,
        export_html=html,
        fetch_doi=fetch_doi,
        review=review,
        llm_model=llm_model,
    )
    try:
        sources = collect_pdfs(pdfs, recursive=recursive)
        if not sources:
            raise ValueError("No PDF files found.")
        if citekey is not None and len(sources) > 1:
            raise ValueError("--citekey can only be used with a single PDF.")
        cfg = options.apply_to(_load_config(config_file))
        pipeline = build_pipeline(
            cfg, on_progress=lambda msg: log.print(f"  [dim]{escape(msg)}[/dim]")
        )
    except (
        OSError,
        BackendNotAvailableError,
        ValueError,
        PrivacyViolationError,
        LlmConnectionError,
        PluginError,
    ) as exc:
        if json_output:
            typer.echo(batch_json([], error=str(exc)))
        log.print(f"[red]Error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=1) from exc

    outcomes = [ConversionOutcome(filename=pdf.name, source_pdf=str(pdf)) for pdf in sources]
    for number, outcome in enumerate(outcomes, start=1):
        if len(outcomes) > 1:
            log.print(f"[dim]\\[{number}/{len(outcomes)}][/dim] {escape(outcome.filename)}")
        # Backends may print; stdout must stay valid JSON
        with redirect_stdout(sys.stderr) if json_output else nullcontext():
            result = outcome.record(
                partial(
                    pipeline.run,
                    Path(outcome.source_pdf),
                    output_root=output,
                    review=cfg.llm.enabled,
                    export_html=cfg.conversion.export_html,
                    citekey_override=citekey,
                )
            )
        print_outcome(log, outcome, result)

    if json_output:
        typer.echo(batch_json(outcomes))
    failed = sum(outcome.status == OutcomeStatus.ERROR for outcome in outcomes)
    if len(outcomes) > 1:
        log.print(f"[bold]{len(outcomes) - failed} converted, {failed} failed[/bold]")
    if failed:
        raise typer.Exit(code=1)


@app.command()
def backends(
    config_file: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Path to TOML configuration file."),
    ] = None,
) -> None:
    """List registered PDF conversion backends and their installation status."""
    cfg = _load_config_or_exit(config_file)
    registry = create_default_registry()

    table = RichTable(title="Registered PDF Backends")
    table.add_column("Backend", style="bold")
    table.add_column("Available")
    table.add_column("Default")

    for name in registry.list_names():
        available = registry.is_available(name, cfg.conversion)
        avail = "[green]yes[/green]" if available else "[yellow]no[/yellow]"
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
    cfg = _load_config_or_exit(config_file)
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
    _load_config_or_exit(config_file)
    console.print(f"[green]Starting anypdf2md local UI[/green] at http://127.0.0.1:{port}")
    console.print("[dim]Press Ctrl+C to stop.[/dim]")
    run_ui_server(
        host="127.0.0.1",
        port=port,
        config_path=config_file,
        open_browser=not no_browser,
    )


@app.command()
def mcp(
    output: Annotated[
        str,
        typer.Option(
            "--output", "-o", help="Folder of the converted documents. Empty uses the setting."
        ),
    ] = "",
    config_file: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Path to TOML configuration file."),
    ] = None,
) -> None:
    """Run the local MCP server, which an assistant such as Claude Desktop starts by itself."""
    # Standard output belongs to the protocol, so every message goes to stderr
    if find_spec("mcp") is None:
        Console(stderr=True).print(
            "[red]Error:[/red] the MCP server is not installed. Install it with: "
            'uv tool install --python 3.12 "anypdf2md\\[mcp]"'
        )
        raise typer.Exit(code=1)
    from anypdf2md.mcp_server.environment import apply_environment, given
    from anypdf2md.mcp_server.server import create_server

    config_path = config_file.expanduser().absolute() if config_file is not None else None

    def load() -> AppConfig:
        config = load_config(config_path)
        apply_environment(config)
        if output_dir := given(output):
            config.mcp.output_dir = output_dir
        return config

    add_local_tools_to_path()
    create_server(load).run()


@config_app.command("show")
def config_show(
    config_file: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Path to TOML configuration file."),
    ] = None,
) -> None:
    """Print the resolved configuration as JSON."""
    cfg = _load_config_or_exit(config_file)
    console.print_json(cfg.model_dump_json(indent=2))


@llm_app.command("check")
def llm_check(
    config_file: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Path to TOML configuration file."),
    ] = None,
) -> None:
    """Verify LLM server connectivity, privacy guard, and selected model."""
    cfg = _load_config_or_exit(config_file)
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
