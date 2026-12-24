# Security Policy

## Reporting a vulnerability

Use **Security > Report a vulnerability** on the GitHub repository to report it privately. Please do not open a public issue. Include the version, steps to reproduce, and impact. Do not attach confidential PDFs.

Fixes are released for the latest version only.

## Security model

- **PDFs are untrusted.** Exported HTML is sanitized, and figures are read only from the backend's own output. The converters (MinerU, Docling, Marker) are third-party programs that parse the file, so keep them updated.
- **Converted text is untrusted too.** A PDF can contain hidden instructions aimed at an LLM. Treat the output as data.
- **The Web UI is for the local user.** It binds to localhost and rejects requests from other sites. It has no login, so do not expose it through a proxy or tunnel.
- **Content stays local by default.** External LLM APIs require explicit opt-in. DOI lookup sends only the DOI to CrossRef and can be disabled with `--no-fetch-doi`.
- **The configuration file is trusted.** It sets which programs are run and is also loaded from the current folder, so do not run the tool inside folders you do not trust.

## Dependency audits

CI audits every locked dependency on each change and weekly. MinerU and Marker are installed separately, so their latest versions are audited weekly. Update them with `uv tool upgrade mineru marker-pdf`.

### Accepted vulnerabilities

| ID | Package | Reason |
|---|---|---|
| CVE-2026-137940 | Pillow <= 13.0.0 | No fixed release on PyPI as of 2026-12-24. It affects `ImageMath`, which neither this project nor its installed dependencies use. Remove this exception when a fixed version is released. |
