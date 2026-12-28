# Architecture & Extensibility Guide

`anypdf2md` is structured around **SOLID** principles and a **Ports & Adapters** architecture so that every conversion stage can be replaced, extended, or tested in complete isolation without touching the core orchestrator.

---

## High-Level Pipeline

```mermaid
flowchart LR
    PDF["Local PDF"] --> B["PdfBackend<br/>(MinerU / Docling / Marker)"]
    B --> PP["PostProcessors<br/>Noise -> Structure -> Media -> Pagination"]
    PP --> ME["MetadataExtractors<br/>Local -> CrossRef DOI (on by default, papers only)"]
    ME --> QC["QualityCheckers<br/>Order / Tables / Figures / Refs / YAML"]
    QC --> LLM["Optional LlmReviewer (--review)<br/>OpenAI-compatible vision API (flagged pages only)"]
    LLM --> CK["CitekeyGenerator + CitekeyResolver<br/>Better BibTeX pattern, collision-safe"]
    CK --> NR["NoteRenderer + Optional HtmlRenderer"]
    NR --> AW["ArticleWriter<br/>md, optional html, figures/, compressed pdf, meta.json, report"]
```

---

## SOLID Design Mapping

- **Single Responsibility (SRP)**:
  - `src/anypdf2md/backends/`: PDF extraction adapters only (`MinerUBackend`, `DoclingBackend`, `MarkerBackend`). `CliBackend` holds everything shared by backends that run an external command. `WorkerProcess` runs a Python library (Docling) in a separate process, so a hang can be stopped without losing the batch or the UI.
  - `src/anypdf2md/postprocess/`: focused document cleaners (`AcademicNoisePostProcessor`, `AcademicStructurePostProcessor`, `FigureAndTablePostProcessor`, `PageAlignmentPostProcessor`, `PageMarkerPostProcessor`).
  - `src/anypdf2md/metadata/`: local heuristics (`LocalAcademicMetadataExtractor`) separated from optional DOI lookup (`CrossRefDoiMetadataExtractor`), plus `GeneralMetadataExtractor` for documents that are not papers.
  - `src/anypdf2md/quality/`: independent checkers (`ReadingOrderChecker`, `TableQualityChecker`, `FigureCaptionChecker`, `ReferencesChecker`, `FrontmatterQualityChecker`) and `PageReviewPolicy`, the single rule that flags pages for the report and for `--review`.
  - `src/anypdf2md/llm/`: privacy-guarded client (`OpenAICompatibleClient`), page PNG renderer (`PdfPageImageRenderer`), and selective surgical auditor (`SelectiveVisionLlmReviewer`).
  - `src/anypdf2md/services/`: `BetterBibTexCitekeyGenerator`, `FilesystemCitekeyResolver`, `PypdfCompressor`, `JinjaNoteRenderer`, `JinjaHtmlRenderer`, `FilesystemArticleWriter`, `MarkdownReportRenderer`, `ConversionPipeline`, and `build_pipeline` (`factory.py`, which also picks the stages for each document type). `ConversionOptions` and `ConversionOutcome` are the input and output shared by the CLI and the Web UI.
  - `src/anypdf2md/ui/`: local-only stdlib HTTP server strictly bound to `127.0.0.1`: `handler.py` (routes and request guards), `jobs.py` (background conversions), `status.py`, `multipart.py`, `desktop.py` (Finder), and `index.html`.
  - `src/anypdf2md/mcp_server/`: local MCP server. See [MCP Server](#mcp-server).
  - `scripts/create_macos_app.py`: builds a clickable macOS `AnyPDF2MD.app` launcher bundle with a generated `.icns` icon.
  - `packaging/mcpb/`, `scripts/build_mcpb.py`, `scripts/check_mcpb.py`: Claude Desktop bundle. See [Claude Desktop Bundle](#claude-desktop-bundle).
- **Open/Closed (OCP)**:
  - Backends, post-processors, metadata extractors, and quality checkers can come from other installed packages. See [Writing a plugin](#writing-a-plugin).
  - Add a `ModelDiscovery` (`llm/discovery.py`) to support another local server's native model API.
- **Liskov Substitution (LSP)**:
  - Every `PdfBackend` honors `domain.protocols.PdfBackend` and returns a consistent `Document`.
- **Interface Segregation (ISP)** & **Dependency Inversion (DIP)**:
  - `src/anypdf2md/domain/protocols.py` defines small, focused `typing.Protocol` contracts.
  - `ConversionPipeline` depends exclusively on those protocols, enabling fast unit tests with synthetic doubles.

---

## Privacy Guarantees

1. **No PDF content egress by default**: PDFs, text, and rendered page images only leave the machine if the user opts in to an external LLM API, or uses an assistant through the [MCP server](#mcp-server): what the assistant reads goes to its provider.
2. **Local LLM guard**: `OpenAICompatibleClient.ensure_privacy()` refuses any non-local endpoint (`localhost`, `127.0.0.1`, `::1`) unless `llm.allow_remote_host = true` is explicitly configured. External APIs also require an explicit model, HTTPS when a key is set, and are recorded in the conversion report.
3. **DOI-only optional lookup**: `CrossRefDoiMetadataExtractor` transmits only the URL-encoded DOI string and degrades gracefully when offline. The answer is only used when its title matches the document, because the DOI may be of a cited work.
4. **No proxy for local LLM traffic**: requests to local endpoints bypass `http_proxy` and system proxy settings.

## Untrusted Input

- PDF content is untrusted. `html_sanitizer.py` applies an allowlist to exported HTML, and the template adds a Content-Security-Policy that blocks scripts and remote images.
- Figures are only read from inside the backend's own output directory.
- The Web UI rejects requests whose `Host` or `Origin` is not its own local address and limits upload size (`ui.max_upload_mb`).

---

## Page Numbers

Each built-in backend reports the exact page of its output (MinerU's zip bundle, Marker's paginated output, Docling's page breaks) by inserting `<!-- page: N -->` lines (`page_markers.py`). `PageAlignmentPostProcessor` removes them and fills `Document.pages` and `Document.page_starts`. After metadata extraction and quality checks, `PageMarkerPostProcessor` writes them back.

For MinerU, `mineru_layout.py` finds each detected block in the Markdown, and `recovery.py` compares the blocks with the PDF text layer to put back what was left out. `running_lines.py` finds the last copy of each repeated header or footer, which is kept once in `general` documents and may give a warning in papers, and `garbled_lines.py` replaces a line whose letters MinerU wrote out of order. Uncertain cases, such as stacked fractions, are kept as pictures. `pdf_pages.stamps` reads the digital signatures, stamps, and text boxes that lie over a page: in a copy in memory, it removes the content of the page, because PDFium only gives the text of an annotation after drawing it on the page.

`running_copies.py` decides when two headers or footers are copies: only the number of the page may change. A date, an amount, or the number of a document makes another line. The recovery and the final cleanup (`postprocess/noise.py`) use the same rule, so the second never removes what the first put back.

A PDF can print a line that looks like a marker. MinerU escapes it, but other backends may not, so `split_page_markers` keeps the longest growing series that fits the PDF, escapes the other lines, and adds a warning.

If a backend does not report pages, they are estimated from the PDF text. Estimates are used for warnings and `--review`, but never written as markers.

---

## Memory

MinerU's peak memory grows with the number of pages, and it does not check the available RAM. `backends/memory_plan.py` divides a long PDF into page ranges of similar size that fit `max_memory_share` of the **total** RAM, so the same computer always gives the same result. Free memory is only used for warnings.

`backends/page_triage.py` keeps plain pages away from the full tier. It first looks at what is drawn on each page (images, lines, math fonts, form fields, notes), then checks what the `flash` tier found: a table, a formula, three texts side by side, a paragraph out of the order of the PDF text, hidden text, or body text taken for a header or a footnote send the page to the full tier. `backends/page_parts.py` then puts the pages of both tiers in order by their markers. Every page must be read exactly once, and must have a marker, be blank, or continue the page before it. If any step fails, the full tier reads the whole PDF.

A page that is refused after `flash` read it is cut from the output, together with the pages that share a paragraph with it. `flash` only runs again when too few pages are left. By default, all this is only used without a GPU or when the PDF does not fit in the memory at once. `backends/mineru_device.py` asks `mineru-kit hardware info`, which only reads and gives the choice of MinerU itself. An unknown answer means the full tier for every page.

The `flash` tier marks many lines of common text as headings. `backends/light_headings.py` removes the mark from pieces of sentences and from page headers, and adds it to numbered titles in bold or capital letters. It looks only at the text, and never changes the words. `backends/light_text.py` joins a paragraph that the tier cut in two, only when the position of the lines proves it, and keeps one copy of a logo repeated on the pages, only when the pictures are equal.

`backends/text_layer.py` reads the text of the PDF once per conversion, and `backends/mineru_bundle.py` turns each output of MinerU into Markdown.

`MinerUBackend` asks MinerU once whether the whole PDF needs OCR and uses the answer for every part, because a part with few words could be sent to OCR by mistake. `join_page_ranges` rebuilds a paragraph divided between two parts. A table that crosses the division stays in two pieces.

Converters run with `HF_DEACTIVATE_ASYNC_LOAD=1` (`child_env.py`), because loading models in several threads can deadlock.

A backend can implement `PreflightBackend` to show messages before a conversion. They go to the terminal, the Web UI log, and `notices` in the JSON result.

---

## MCP Server

`anypdf2md mcp` serves tools over stdin and stdout with the official Python SDK, an optional extra. Only `server.py` imports it.

| Module | Responsibility |
|---|---|
| `server.py` | Names, descriptions, and annotations of the tools. Runs each one in a thread |
| `tools.py`, `messages.py` | What each tool does, and the text it returns |
| `input_path.py` | Pasted paths, `file://` addresses, and what may be opened |
| `library.py`, `document_text.py`, `search.py` | Converted documents by id, page, section, and words |
| `conversions.py` | Queue with one conversion at a time, and its cancellation |
| `active_conversion.py` | Tells the servers of other applications what is being converted |
| `engine.py` | Which MinerU to use, and whether its models are there |
| `setup_tools.py`, `setup_worker.py` | Installation of MinerU, with the permission of the user |
| `environment.py`, `file_lock.py` | Settings from environment variables, and locks between processes |
| `child_process.py` | A process that ends with the server. Used by `conversion_worker.py`, `image_worker.py`, and `setup_worker.py` |

- **The output folder is the only storage.** The id of a document is the start of the SHA-256 of its PDF, which `meta.json` already has. The folder is read on every call, so documents that the user edits, moves, or deletes are noticed, and a restart loses nothing but the queue.
- **A saved result is always reused.** `meta.json` records the settings that can change the text (`text_settings.py`). When they are different, the answer says so and the assistant can ask for a new conversion.
- **The text always belongs to the PDF of its id.** The PDF is hashed before the conversion and again when it is saved, and a difference is an error. `writer.py` prepares every file in a hidden folder and then replaces the old ones, so a failure keeps the earlier result.
- **Words of the PDF stay in marked blocks.** Titles, file names, warnings, and figure names go in `<document_details>`, and text in `<document_text>`. Only our own words are outside.
- **Warnings travel with the text.** `meta.json` records them by page (`saved_warnings.py`), and every reading returns those of its pages, pages without text, and changes made by hand. Folders from older versions have no such record, which is also said.
- **Third-party code never runs in the server.** Conversions and PDF rendering use child processes. Each one holds a pipe to the server; when it closes, even because the server was killed, the child stops its converter, removes its temporary files, and ends. A lock file in the output folder keeps servers of different applications from converting at the same time.
- **MinerU and Docling download nothing without permission.** Conversions run with `MINERU_MODEL_SOURCE=local` and `HF_HUB_OFFLINE=1`, so a missing model is an error that leads to `start_setup`. That tool only shows sizes until it is called with `user_agreed=true`. Marker does not follow these variables, so the answer warns that it can download its models.
- **The MinerU of the user is never changed.** It is used when its version and models are good. Otherwise a separate copy is installed in `setup.folder`, with its own `MINERU_HOME` and without the inherited `UV_*` and `MINERU_*` variables. `setup.json` in that folder keeps the state, and a lock tells other servers that a setup is running. A setup that stopped has a step in the file but no lock.
- **Standard output belongs to the protocol.** The SDK moves it to a private descriptor, child processes do the same, and a late `print` goes to stderr.
- **Results are plain text.** Structured results would repeat the document text, and a client that shows only one of the copies could hide the warnings.
- **Settings are read on every call**, except that `document_type` comes from `[mcp]`, page markers are always on, and the LLM review is always off.

### Claude Desktop Bundle

An `.mcpb` file is a zip that Claude Desktop installs. Ours has no Python packages: Claude Desktop runs its own `uv`, which downloads Python 3.12 and the packages of the `uv.lock` in the bundle, and then `anypdf2md mcp`.

- **`packaging/mcpb/` has only what is written by hand:** the manifest, the start script, and the icon. `build_mcpb.py` adds the version of the package, the license, `pyproject.toml`, and `uv.lock`. The `0.0.0` in the manifest is always replaced.
- **The lock is made during the build.** It needs the hash of the `anypdf2md` wheel on PyPI, which only exists after the release. The other packages keep the versions of the `uv.lock` of the project, so the bundle runs what the tests ran.
- **`tests/unit/test_mcp_bundle.py` compares the manifest with the server:** tools, version, and settings.

```bash
uv run python scripts/build_mcpb.py --local-wheel   # dist/anypdf2md-<version>-local.mcpb, with this code
uv run python scripts/build_mcpb.py                 # dist/anypdf2md-<version>.mcpb, with the version on PyPI
uv run python scripts/check_mcpb.py dist/<file>     # starts it like Claude Desktop, and calls get_status
```

`bundle.yml` does this on Windows and macOS for each change. On a `v*` tag, `release.yml` publishes to PyPI, builds the bundle from there, and attaches it with its SHA-256 to the GitHub release, or to a new draft when the tag has no release yet.

---

## Writing a plugin

Publish a package that declares an entry point in one of these groups:

| Group | Called with | Must implement (`domain/protocols.py`) |
|---|---|---|
| `anypdf2md.backends` | `ConversionConfig` | `PdfBackend` |
| `anypdf2md.post_processors` | `AppConfig` | `PostProcessor` |
| `anypdf2md.metadata_extractors` | `AppConfig` | `MetadataExtractor` |
| `anypdf2md.quality_checkers` | `AppConfig` | `QualityChecker` |

```toml
# pyproject.toml of your package
[project.entry-points."anypdf2md.quality_checkers"]
units = "my_package:UnitsChecker"
```

```python
class UnitsChecker:
    name = "units"

    def __init__(self, config: AppConfig) -> None: ...

    def check(self, document: Document) -> list[QualityIssue]: ...
```

Install it in the same environment as `anypdf2md` and enable it in the configuration file:

```toml
[plugins]
quality_checkers = ["units"]
```

Backends are chosen with `--backend <name>` instead. Rules:

- Stages run only when listed in `[plugins]`, after the built-in ones and in the given order.
- A plugin cannot replace a built-in backend of the same name.
- Post-processors may receive `<!-- page: N -->` lines and must keep them.
- Metadata extractors and quality checkers must not change `document.markdown`.
- Plugins run with your permissions. Keep document content on the machine, or tell users clearly when it leaves.

---

## Extension Points for Future Phases

The codebase is intentionally prepared for the next planned milestones without carrying speculative runtime overhead today:

1. **Zotero Integration**:
   - Deterministic Better BibTeX citekeys (`[auth][year][shorttitle]`) serve as the shared primary key.
   - `Metadata.zotero_key` and the frontmatter `zotero_key` field are reserved.
   - The `<!-- anypdf2md:zotero:start --> ... <!-- anypdf2md:zotero:end -->` delimited block in `templates/reading_note.md.j2` is preserved automatically on re-conversion and ready for `Section/Subsection: Quote -> Annotation (color)` synchronization.
2. **Obsidian Leituras & Dataview Sync**:
   - Delimited blocks (`reading-notes`, `zotero`, `tasks`) ensure re-running `anypdf2md convert` updates only the article body while preserving everything written by hand.
   - Dataview-compatible frontmatter fields (`type`, `status`, `rating`, `project`, `added`, `read_date`, `tags`, `pdf`) are fully configurable via `config.toml` and custom Jinja2 templates.
3. **Folder Watcher**:
   - `ConversionPipeline.run()` is stateless and re-entrant, allowing a future `anypdf2md watch <dir>` command to invoke it directly, as `convert` already does for several PDFs.
4. **Open-Source Packaging & Obsidian Plugin**:
   - Core templates (`reading_note.md.j2`, `article_note.md.j2`, `article.html.j2`) and the local UI assets are bundled into the Python wheel, while user overrides via `paths.note_template`, `paths.article_template`, and `paths.html_template` take precedence.
   - Because all domain objects are plain dataclasses and `ConversionPipeline.run()` returns a structured `ConversionResult`, wrapping it in a bridge for an Obsidian plugin requires no changes to the core.
