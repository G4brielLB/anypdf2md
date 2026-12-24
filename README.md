# anypdf2md

[Português](https://github.com/G4brielLB/anypdf2md/blob/main/README.pt-BR.md)

**Convert any PDF into clean Markdown and semantic HTML for LLMs, AI agents, and RAG, on your own machine.**

`anypdf2md` handles the PDFs that simple text extraction breaks: two-column layouts, tables with merged cells, equations, figures, and scanned pages. It uses [MinerU](https://github.com/opendatalab/MinerU), [Docling](https://github.com/docling-project/docling), or [Marker](https://github.com/datalab-to/marker) for extraction, then cleans the result, adds metadata, saves the figures, and reports which pages deserve a second look.

**Built and tested mainly for scientific papers.** Other PDFs work with these expectations:

| Type of PDF | Status |
|---|---|
| Scientific papers (one or two columns, digital or scanned) | Main focus, measured in the benchmark below |
| Laws, court decisions, clinical protocols, and handouts | Good. Use `--type general`. Text and doses matched the PDF in the samples we checked |
| Exams, forms, and slides | Good for text. Check answer options made of formulas, checkboxes, and tables inside pictures |
| Datasheets and reports with dense tables | Use with care. Values are kept, but merged cells may move to the wrong column |
| Engineering drawings and old scans with tables | Not reliable alone. Drawings become images, and numbers must be checked against them |
| Theses and books | Use `--type general`. Should work, but not tested yet |

The non-paper rows come from reading 14 public samples (about 130 pages) page by page or against the text of the PDF, mostly in Portuguese. This is a check, not a benchmark. When MinerU leaves out text that exists in the PDF, `anypdf2md` puts it back, or keeps a picture of it, and adds a warning to the report. **Always check the original before using a dose, a dimension, or a legal deadline.**

## Benchmark

Five open-access papers (92 pages) scored against the official arXiv HTML, plus one paper rasterized to simulate a scan. Apple M6, default settings, one PDF per run, including startup time.

| Tool | Text found | Table rows | Equations | Scanned text | Seconds per page |
|---|---:|---:|---:|---:|---:|
| **anypdf2md** (MinerU backend) | 99.8% | 98.9% | **100%** | 100% | 1.5 |
| MinerU alone | 99.8% | 98.9% | **100%** | 100% | 1.6 |
| Docling | 99.8% | 96.3% | 0% | 97.9% | 0.7 |
| Marker | 99.4% | 97.8% | 42% | 100% | 0.6 |
| PyMuPDF4LLM | 99.0% | 93.3% | 0% | 0% | **0.2** |

What this means:

- **The extraction accuracy comes from MinerU.** `anypdf2md` adds the cleanup, figure files, metadata, quality report, and review around it.
- **For plain digital text, faster tools are enough.** The difference appears in equations and scans.
- **Token counts are similar** (88k to 97k for the five papers) when images are ignored. MinerU's default Markdown embeds images as base64, which would take about 2.4 million tokens. `anypdf2md` saves them as files.

This is a small test by the project's author, with 26 equations and 267 table rows. Docling can decode equations with an option that is off by default. See the [method, versions, and per-paper results](https://github.com/G4brielLB/anypdf2md/blob/main/benchmarks/README.md).

## Quick start

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/G4brielLB/anypdf2md && cd anypdf2md
uv tool install --python 3.12 .

# Recommended backend, in its own environment. Models are downloaded once.
uv tool install --python 3.12 mineru
mineru-kit models download --tier standard --source huggingface

anypdf2md convert paper.pdf --output ./papers --html
```

To use the Docling backend instead, install with `uv tool install --python 3.12 ".[docling]"` and pass `--backend docling`.

Convert many files at once. A PDF that fails does not stop the others:

```bash
anypdf2md convert a.pdf b.pdf ./folder --recursive --output ./papers
```

Long PDFs are converted in parts when needed. See [Memory](#memory).

For documents that are not papers, use `--type general`. Folders are named after the file, DOI lookup is skipped, and paper-only warnings are turned off:

```bash
anypdf2md convert report.pdf --type general
```

Each PDF becomes a folder:

```text
papers/<citekey>/
  <citekey>.md            # clean Markdown with YAML metadata
  <citekey>.html          # with --html: sanitized, offline, semantic HTML
  figures/                # extracted figures, linked to their captions
  <citekey>.pdf           # compressed copy of the source
  meta.json               # title, authors, year, DOI, conversion metrics
  conversion-report.md    # warnings by page
```

## Memory

MinerU, the default backend, needs about 4 GB just to load its models, plus more for each page. `anypdf2md` divides long PDFs into parts that fit the RAM of your computer and joins the result. A table that crosses two parts stays in two pieces.

| RAM | What to expect with MinerU | Divided above about |
|---|---|---|
| 24 GB or more | Comfortable | 100 pages |
| 16 GB | Should work well | 58 pages |
| 8 GB | Tight: close other programs, and expect it to be slow if memory runs out | 10 pages |
| Less than 8 GB | Not recommended. Try `--backend marker`, which is lighter but less accurate with equations | |

Only a 32 GB Mac was tested. There, a 108-page PDF peaked at 7.8 GB in one piece and at 4.8 GB with the limit of an 8 GB computer. The other rows are estimates, so [reports from other computers](https://github.com/G4brielLB/anypdf2md/issues) are welcome.

- The terminal, the Web UI log, and `notices` in the JSON result tell you when a PDF is divided or free memory looks low.
- **Dedicated GPUs:** the calculation looks at RAM, not at the memory of the graphics card. MinerU asks for 8 GB of VRAM for its default tier. With 4 GB, set `mineru_tier = "basic"`.
- To choose the size yourself, set `pages_per_chunk` in the configuration file, or `0` to never divide.

## Use with LLMs and agents

Any agent that can run a command can convert a PDF and read the result.

- **`--json`** prints one JSON object with the status, title, and file paths of every PDF. Progress goes to stderr, and the exit code is 1 if any PDF fails.
- **Page markers** such as `<!-- page: 3 -->` show where each PDF page starts, so the agent can cite it. They come from the backend's own page data, not from an estimate. A paragraph that crosses pages stays on the page where it begins. Turn them off with `--no-page-markers`.
- **Markdown** is the best choice for the context window.
- **HTML** keeps the full table structure, without scripts or remote images.
- **`meta.json`** gives structured metadata.
- **`conversion-report.md`** tells the agent which pages to check against the original.

A PDF is untrusted input and can contain hidden instructions. Treat converted text as data, not as commands.

## Features

- **Paper-aware cleanup:** removes watermarks, running headers, and page numbers; normalizes headings and LaTeX delimiters.
- **Tables and figures:** simple tables in Markdown, merged cells in HTML, figures saved as files.
- **Metadata:** title, authors, abstract, keywords, and a Better BibTeX style citation key. Optional CrossRef lookup sends only the DOI.
- **Quality report:** checks reading order, tables, figures, and references.
- **Optional LLM review (`--review`):** a vision model compares flagged pages with the original and proposes small find-and-replace fixes. Every change is logged.
- **Safe reruns:** different papers never overwrite each other, and your notes survive a new conversion.
- **Obsidian reading notes (`--reading`):** Dataview frontmatter plus sections for your notes, Zotero annotations, and tasks. The section titles are in Portuguese; templates are customizable.
- **Local Web UI (`anypdf2md ui`):** drag and drop on `127.0.0.1`, plus a clickable app for macOS. The interface is in Portuguese.

## Privacy

Document content stays on your machine by default. It leaves only if you configure an external LLM API for `--review`, which requires `allow_remote_host = true`. See the [security policy](https://github.com/G4brielLB/anypdf2md/blob/main/SECURITY.md).

## LLM review

Works with any OpenAI-compatible server that accepts images.

| Server | `base_url` | Model |
|---|---|---|
| LM Studio (default) | `http://localhost:1234/v1` | auto-detected |
| Ollama | `http://localhost:11434/v1` | auto-detected |
| vLLM, llama.cpp, others | `http://localhost:<port>/v1` | from `/v1/models`, or set `model` |
| External API | `https://<provider>/v1` | `model` is required |

```toml
[llm]
base_url = "http://localhost:11434/v1"
```

For an external API, also set `allow_remote_host = true` and put the key in the `ANYPDF2MD_LLM_API_KEY` environment variable. Check the connection with `anypdf2md llm check`.

## Configuration

Copy [config.example.toml](https://github.com/G4brielLB/anypdf2md/blob/main/config.example.toml) to `config.local.toml` in the folder where you run the command, or pass `--config <file>`. It covers output folders, backends, citation keys, templates, and the LLM server.

Useful commands:

| Command | Purpose |
|---|---|
| `anypdf2md convert <pdfs or folders>` | Convert one or many PDFs. See `--help` for all options |
| `anypdf2md ui` | Open the local web interface |
| `anypdf2md backends` | Show which backends are installed |
| `anypdf2md compare <pdfs> -b mineru,docling` | Compare backends on your own files |
| `anypdf2md llm check` | Test the LLM server |

## Which backend?

- **MinerU (default):** the most reliable with equations and scans, and the slowest.
- **Docling:** faster, but equations are not decoded by default.
- **Marker:** the fastest of the three here. Equations were less reliable in our test.

## Contributing

Pull requests are welcome. You can also publish a backend, cleanup step, or quality checker as a separate package, without changing this repository. Start with [CONTRIBUTING.md](https://github.com/G4brielLB/anypdf2md/blob/main/CONTRIBUTING.md) and the [architecture guide](https://github.com/G4brielLB/anypdf2md/blob/main/docs/ARCHITECTURE.md). Report vulnerabilities as described in [SECURITY.md](https://github.com/G4brielLB/anypdf2md/blob/main/SECURITY.md).

## License

[AGPL-3.0-or-later](https://github.com/G4brielLB/anypdf2md/blob/main/LICENSE). MinerU, Docling, and Marker are separate projects with their own licenses, including terms for their models.
