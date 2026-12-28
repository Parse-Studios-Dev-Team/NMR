# Contributing

NMR is a personal bookkeeping app: one balance function, signed amounts, and two dates on every row (`occurred_on` and `posted_on`). HTTP, the web UI, and the MCP server all call that same balance function.

MCP setup is `mcp-server/README.md` and `mcp-server/ATTACH.md`. The server process lives in `mcp-server/`.

## Setup

Follow `INSTALL.md`. Write `.env` with fresh generated secrets before you bind the API anywhere except loopback. Previously published example secrets are refused outside a personal-mode warning. Do not commit a filled-in `.env`.

```bash
docker compose up -d --build
```

## Tests

Backend tests need PostgreSQL and `TEST_DATABASE_URL` pointing at a database whose name contains `nmr_v2_test`.

```bash
cd backend && pytest
cd frontend && npm test
make mcp-test
```

From the repo root, `make mcp-test` runs the MCP server tests (`cd mcp-server && python3 -m pytest`).

Write a failing test first, then the smallest change that makes it pass. Do not weaken or skip existing tests.

## Public export

`scripts/public-export.sh <ref> <output-dir>` writes a local tree from a git ref. It does not create a remote and it does not push. Lab compose, internal runbooks, and agent handoff notes are left out of that tree.

The named-string sweep reads household terms from the gitignored file `scripts/public-export.denylist.local`, or from `NMR_EXPORT_DENYLIST` when that variable is set. The export fails if that file is missing. Do not commit the denylist. A denylist source file inside the archived tree also fails the export.

## Security

Report vulnerabilities privately as described in [SECURITY.md](./SECURITY.md). Do not file a public issue for a suspected vulnerability.

## License

This project is licensed under the GNU Affero General Public License v3.0. See [LICENSE](./LICENSE).
