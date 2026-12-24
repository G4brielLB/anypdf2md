# Architecture & Extensibility Guide

`anypdf2md` is structured around **SOLID** principles and a **Ports & Adapters** architecture so that every conversion stage can be replaced, extended, or tested in complete isolation without touching the core orchestrator.

---

## High-Level Pipeline

```mermaid
flowchart LR
    PDF["Local PDF"] --> B["PdfBackend<br/>(MinerU / Docling / Marker)"]
    B --> PP["PostProcessors<br/>Noise -> Structure -> Media -> Pagination"]
    PP --> ME["MetadataExtractors<br/>Local -> CrossRef DOI (opt-in)"]
    ME --> QC["QualityCheckers<br/>Order / Tables / Figures / Refs / YAML"]
    QC --> LLM["Optional LlmReviewer (--review)<br/>OpenAI-compatible vision API (flagged pages only)"]
    LLM --> CK["CitekeyGenerator + CitekeyResolver<br/>Better BibTeX pattern, collision-safe"]
    CK --> NR["NoteRenderer + Optional HtmlRenderer"]
    NR --> AW["ArticleWriter<br/>md, optional html, figures/, compressed pdf, meta.json, report"]
```

---

## SOLID Design Mapping

- **Single Responsibility (SRP)**:
  - `src/anypdf2md/backends/`: PDF extraction adapters only (`MinerUBackend`, `DoclingBackend`, `MarkerBackend`).
  - `src/anypdf2md/postprocess/`: focused document cleaners (`AcademicNoisePostProcessor`, `AcademicStructurePostProcessor`, `FigureAndTablePostProcessor`, `PageAlignmentPostProcessor`).
  - `src/anypdf2md/metadata/`: local heuristics (`LocalAcademicMetadataExtractor`) separated from optional DOI lookup (`CrossRefDoiMetadataExtractor`).
  - `src/anypdf2md/quality/`: independent checkers (`ReadingOrderChecker`, `TableQualityChecker`, `FigureCaptionChecker`, `ReferencesChecker`, `FrontmatterQualityChecker`).
  - `src/anypdf2md/llm/`: privacy-guarded client (`OpenAICompatibleClient`), page PNG renderer (`PdfPageImageRenderer`), and selective surgical auditor (`SelectiveVisionLlmReviewer`).
  - `src/anypdf2md/services/`: `BetterBibTexCitekeyGenerator`, `FilesystemCitekeyResolver`, `PypdfCompressor`, `JinjaNoteRenderer`, `JinjaHtmlRenderer`, `FilesystemArticleWriter`, `ConversionPipeline`, and `build_pipeline` (`factory.py`).
  - `src/anypdf2md/ui/`: local-only stdlib HTTP server (`server.py`) and drag-and-drop web UI (`index.html`) strictly bound to `127.0.0.1`, reusing `build_pipeline` directly.
  - `scripts/create_macos_app.py`: builds a clickable macOS `AnyPDF2MD.app` launcher bundle with a generated `.icns` icon.
- **Open/Closed (OCP)**:
  - Register new backends in `BackendRegistry` without modifying `ConversionPipeline`.
  - Add a `ModelDiscovery` (`llm/discovery.py`) to support another local server's native model API.
  - Append new `PostProcessor`, `MetadataExtractor`, or `QualityChecker` implementations directly into the pipeline tuples.
- **Liskov Substitution (LSP)**:
  - Every `PdfBackend` honors `domain.protocols.PdfBackend` and returns a consistent `Document`.
- **Interface Segregation (ISP)** & **Dependency Inversion (DIP)**:
  - `src/anypdf2md/domain/protocols.py` defines small, focused `typing.Protocol` contracts.
  - `ConversionPipeline` depends exclusively on those protocols, enabling fast unit tests with synthetic doubles.

---

## Privacy Guarantees

1. **No PDF content egress by default**: PDFs, text, and rendered page images only leave the machine if the user opts in to an external LLM API.
2. **Local LLM guard**: `OpenAICompatibleClient.ensure_privacy()` refuses any non-local endpoint (`localhost`, `127.0.0.1`, `::1`) unless `llm.allow_remote_host = true` is explicitly configured. External APIs also require an explicit model, HTTPS when a key is set, and are recorded in the conversion report.
3. **DOI-only optional lookup**: `CrossRefDoiMetadataExtractor` transmits only the URL-encoded DOI string and degrades gracefully when offline.
4. **No proxy for local LLM traffic**: requests to local endpoints bypass `http_proxy` and system proxy settings.

## Untrusted Input

- PDF content is untrusted. `html_sanitizer.py` applies an allowlist to exported HTML, and the template adds a Content-Security-Policy that blocks scripts and remote images.
- Figures are only read from inside the backend's own output directory.
- The Web UI rejects requests whose `Host` or `Origin` is not its own local address and limits upload size (`ui.max_upload_mb`).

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
3. **Batch Processing & Folder Watcher**:
   - `ConversionPipeline.run()` is stateless and re-entrant, allowing a future `anypdf2md watch <dir>` or `anypdf2md batch <dir>` command to invoke it directly.
4. **Open-Source Packaging, MCP Server & Obsidian Plugin**:
   - Core templates (`reading_note.md.j2`, `article_note.md.j2`, `article.html.j2`) and the local UI assets are bundled into the Python wheel, while user overrides via `paths.note_template`, `paths.article_template`, and `paths.html_template` take precedence.
   - Because all domain objects are plain dataclasses and `ConversionPipeline.run()` returns a structured `ConversionResult`, wrapping it in an MCP server or CLI bridge for an Obsidian plugin requires no changes to the core.
