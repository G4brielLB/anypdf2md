# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/). This project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-25

First public version.

- PDF to Markdown and optional semantic HTML, with MinerU, Docling, and Marker backends.
- MinerU 4.5.2 or newer is required, because older versions can fail on PDFs with stamps.
- Batch conversion of files and folders, with JSON output for scripts and agents.
- Exact page markers in the Markdown.
- Long PDFs are converted in parts that fit the computer's RAM, with a warning when memory is low.
- `general` document type for reports, books, and other PDFs that are not papers.
- Text that MinerU leaves out is recovered from the PDF, as text or as a picture, with a warning in the report.
- A lost line is also recovered when its words exist only in separate places of the page, such as a party in a lawsuit.
- Large scanned tables also keep their picture, because they may hide drawings.
- Page numbers and running headers are only removed at the edges of a page, so numbers and short lines in the middle are kept.
- Plugins: backends, post-processors, metadata extractors, and quality checkers from other packages.
- Figures, merged-cell tables, LaTeX equations, bibliographic metadata, and a per-page quality report.
- The configuration file is only loaded from your user folder or with `--config`.
- Hidden text is not recovered, and remote images and active code from a PDF are disabled in the Markdown.
- Notes and PDF copies that you changed are backed up before a new conversion.
- Optional review by any OpenAI-compatible vision LLM, local by default.
- The year of a paper comes from its first page when there is no DOI, with a warning when only the date of the file is known.
- Command line, local drag-and-drop Web UI, and macOS app launcher.
- Obsidian reading notes that preserve your annotations when a PDF is converted again.
- Known limitations, found in real documents, are listed in the README and in the agent skill.
