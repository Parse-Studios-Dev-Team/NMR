# Security

## Reporting a vulnerability

Email [contact@parsestudios.com](mailto:contact@parsestudios.com) with a description of the issue, the affected version or commit, and steps to reproduce. Please do not open a public GitHub issue for a suspected vulnerability.

We aim to acknowledge reports within 3 business days and to share a remediation plan or status update within 14 days, depending on severity. Please give us a reasonable window to ship a fix before any public disclosure.

## Supported versions

Security fixes land on `main` (the latest release). `dev` is the next-release integration branch.

## Security model

NMR is a local-first ledger. The books stay on the machine that runs FastAPI, PostgreSQL, and the web UI.

- **Local-first storage.** Account data lives in the local PostgreSQL volume. There is no bank-sync feed. Statements are recorded documents; the app does not silently overwrite an opening balance.
- **Privacy Gate MCP masking.** The MCP server is a thin HTTP client. Masked readers see banded amounts and sealed handles. An owner stdio session can see exact figures only for accounts that session is allowed to read.
- **Loopback-by-default binding.** Compose publishes the UI, API, and Postgres on `127.0.0.1` unless `NMR_BIND_HOST` is set. Replace every published example secret before binding anywhere except loopback.

See [INSTALL.md](./INSTALL.md) for bind and secret setup, and [mcp-server/ATTACH.md](./mcp-server/ATTACH.md) for MCP attach modes.
