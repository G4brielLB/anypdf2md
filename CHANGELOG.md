# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/). This project uses [Semantic Versioning](https://semver.org/).

## [0.2.0] - 2026-12-27

### Added

- Local MCP server (`anypdf2md mcp`, with the `mcp` extra), so an assistant such as Claude Desktop can convert long PDFs and read them by page, section, or search, with the warnings of each page.
- The MCP server can install MinerU and its models in a separate folder, after the user agrees to the download, and conversions with MinerU or Docling never download anything there.
- Bundle for Claude Desktop (`.mcpb`), which installs the MCP server without a terminal, and a guide for it in English and Portuguese.
- `meta.json` records the warnings by page, the settings that can change the text, and the version used.
- Plain text pages of digital PDFs are read with MinerU's light `flash` tier, and only the other pages use the full tier. Pages with form fields, notes, or stamps, with hidden text, or where the light tier changes the order of the text go to the full tier. If the place of any page is not certain, the full tier reads the whole PDF. Its heading marks are corrected: pieces of sentences and page headers lose the mark, and numbered titles get it. By default (`mineru_fast_plain_pages = "auto"`) this is only used when MinerU has no GPU, or when the PDF does not fit in the memory at once. Use `"on"` or `"off"` to decide yourself.

### Fixed

- A conversion that fails while saving no longer leaves incomplete files in place of the earlier result.
- A PDF that is replaced during its conversion is reported as an error, instead of being saved with the text of the old one.
- A line of the PDF that looks like a page marker no longer changes the page numbers, and is reported.
- A page whose whole text continues a paragraph of the page before is no longer reported as a page with little text.
- On Windows, long folder names are shortened when the path would pass the limit of 259 characters.
- With `--type general`, a footer or header that repeats is kept once, on its last page. Before, the electronic signature, the document number, and the link of a court document were lost without a warning.
- With `--type paper`, the report warns when a header or footer that was left out may sign or identify the document.
- Text at the top of a page that MinerU takes for a header is no longer dropped because it resembles the top of another page. Titles such as "8. Duties of the buyer" and "9. Duties of the seller", and the parties of cases in a gazette, were lost.
- A line that MinerU writes with its letters out of order, such as `i d l t i t p JANE ROE ss na o e e ron camen e or`, is replaced by the same line of the PDF text layer.
- Pages are counted with the same library that reads their text, so a PDF with AES-256 encryption is no longer taken as having one page.
- Dates, amounts, and the numbers of documents and lawsuits are never taken for a page number. Before, receipts, signatures, or clauses that looked alike on many pages could be removed from all of them. With `--type general`, a repeated line is only removed where the PDF prints it at the top or bottom of the page, or in the same place below a tall logo. Its last copy always stays, and the report lists what was removed.
- A signature that is printed once along the margin is kept with `--type general`.
- A number of 8 digits or more that MinerU leaves out of a paragraph or heading, or misreads in a table, is added from the PDF with a warning. In a court gazette, the second number of some lawsuits was lost.
- What was typed in a form field and is missing from the text is reported.
- Digital signatures, stamps, and text boxes that a program added over a page are written at the end of that page, with MinerU. When one has no text that can be read, such as a picture or an invisible signature, the report warns about it. Before, they were lost without a warning.
- MinerU gets more time for long PDFs: `backend_timeout_seconds` now counts for each group of 20 pages (`backend_timeout_pages`).
- Letters such as "fi" and "ff" are read right in PDFs that were saved again by a program that stored another letter for them, such as Safari on macOS. "Defining" became "deyning", with no warning. The original PDF is not changed.
- Letters at the border of two pieces of a line are no longer repeated in the text that is recovered from the PDF, as in "effifficiency".
- With MinerU, a lost line is also recovered when the page has other lines with almost the same words, such as "Irritability: Maximal" in a list of clinical cases.
- A line that MinerU leaves out between two others in small print is recovered. Before, it was taken as part of the line above, with no warning.
- A line that MinerU writes twice, the first time with lost letters, such as `Stabilit Waxin Stability: Waxing`, is written once.
- A long hash or document identifier that MinerU misreads is added from the PDF with a warning.
- The number of a lawsuit that is restored as a header is no longer added again at the end of the page.
- A PDF printed from a browser no longer gets the web address as its title, nor the owner of the computer as its author.
- The warning about digital signatures without text says how many the page has.
- The notice about low memory no longer suggests a command line option, which made no sense in Claude Desktop.

### Changed

- Without a GPU, MinerU uses its `basic` tier. Before, it always used `standard`, which took 17 times longer on a CPU in our test. Set `mineru_tier` to choose another one.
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
