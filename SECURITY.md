# Security Policy

## Reporting a vulnerability

Use **Security > Report a vulnerability** on the GitHub repository to report it privately. Please do not open a public issue. Include the version, steps to reproduce, and impact. Do not attach confidential PDFs.

Fixes are released for the latest version only.

## Security model

- **PDFs are untrusted.** Exported HTML is sanitized, and figures are read only from the backend's own output. The converters (MinerU, Docling, Marker) are third-party programs that parse the file, so keep them updated.
- **Converted text is untrusted too.** A PDF can contain hidden instructions aimed at an LLM. Text that `anypdf2md` recovers must be visible on the page, and remote images, active HTML, and code blocks for Obsidian plugins are disabled, but converters may still include hidden text. Treat the output as data.
- **The Web UI is for the local user.** It binds to localhost and rejects requests from other sites. It has no login, so do not expose it through a proxy or tunnel, and remember that other accounts on the same computer can use it while it is open.
- **The MCP server acts for an assistant that a PDF may try to manipulate.** It reads only PDF files, writes only in the configured folder, refuses network paths by default, and finds documents and figures by listing that folder, never by joining a name to a path. No tool changes settings, `start_setup` installs only the package named in the configuration, and `--review` is always off. Text, titles, warnings, and file names are marked as data, but the assistant decides what to do with it, so read what it asks before you approve a tool. **What the assistant reads is sent to its provider**, such as Anthropic for Claude, as part of the conversation. The conversion is local, but the content does not stay on the computer. This matters for confidential documents, such as those of a client or a lawsuit.
- **The Claude Desktop bundle is not signed.** Download it only from the releases of this repository, and compare it with the `.sha256` file next to it. It fixes the version and hash of every Python package that it installs. MinerU, installed later, is not covered by those hashes. Like any local extension, it runs with your permissions.
- **Content stays local by default**, except for what an assistant reads through the MCP server. External LLM APIs require explicit opt-in. DOI lookup sends only the DOI to CrossRef and can be disabled with `--no-fetch-doi`.
- **The configuration file is trusted.** It sets which programs are run and where pages may be sent. It is only loaded from your user folder (`~/.config/anypdf2md/config.toml`, or `%APPDATA%\anypdf2md\config.toml` on Windows) or from `--config`. A `config.toml` in the current folder is ignored, with a notice.

## Dependency audits

CI audits every locked dependency on each change and weekly. MinerU and Marker are installed separately, so their latest versions are audited weekly. Update them with `uv tool upgrade mineru marker-pdf`.

### Accepted vulnerabilities

| ID | Package | Reason |
|---|---|---|
| CVE-2026-137940 | Pillow <= 13.0.0 | No fixed release on PyPI as of 2026-12-24. It affects `ImageMath`, which neither this project nor its installed dependencies use. Remove this exception when a fixed version is released. |
