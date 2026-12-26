# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/). This project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Plain text pages of digital PDFs are read with MinerU's light `flash` tier, without AI models, and only the other pages use the full tier. Pages where the light tier changes the order of the text go to the full tier. Turn it off with `mineru_fast_plain_pages = false`.

### Changed

- Headers and footers of a PDF converted in parts are compared with the whole document, so a repeated one is no longer restored in each part.

## [0.1.1] - 2026-12-26

### Fixed

- The DOI of a cited work is no longer taken as the DOI of the paper. It is only read from the opening of the paper, before the references, and the CrossRef data is only used when its title matches the document. Otherwise the local data is kept, the DOI is left out, and the report warns about it.
- The DOI is also read from the header and footer of the first page, where many journals print it.
- A DOI linked as `.../full` or `.../abstract` is looked up without that ending.
- A file name left in the PDF by the publisher, such as `219.pmd` or `V36N2a05.indd`, is no longer used as the title.
- Author names from the PDF now use the CrossRef format, `Family, Given`. When any name could be split in two ways, such as "Gabriel García Márquez", the whole list stays as printed. Names of institutions are also kept, when they have a common word such as "Bank" or "Ministério".
- "Wang, Liqiong; Yang, Jinyu" in the author field of a PDF is read as two authors, not four.
- A table with only one column is no longer reported as an error.

### Changed

- The benchmark was measured again with MinerU 4.5.2.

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
