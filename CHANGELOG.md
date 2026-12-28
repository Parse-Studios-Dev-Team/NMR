# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- Runway date tooltip stays clear of the 14D/30D duration chooser on desktop
  and narrow viewports.
- First-run install can use `scripts/setup.sh` instead of a long chain of
  local-tool approvals. Zip archives without `.git` are supported.
- Public export path exclusions, including nested `**` rules, work on macOS
  Bash 3.2 without `globstar` and fail if an excluded path remains.
- Install docs include a Windows PowerShell `.env` snippet that writes UTF-8
  with no BOM.
- Public install docs clone `https://github.com/Parse-Studios-Dev-Team/NMR.git`
  and no longer tell a stranger to check out `dev`.
- The public tree no longer ships a committed env template. Install docs write
  `.env` with freshly generated secrets.
- Settings version falls back to `0.1.0` when git SHA and `NMR_GIT_SHA` are
  unavailable.

### Added

- `GROK_BOT_ACCOUNTANT.md` household accountant guide for Grok Bot.
- Demo seed preset `paycheck-to-paycheck` for a tight family household.
- AGPL-3.0 `LICENSE`, `SECURITY.md`, and `CONTRIBUTING.md` for a public source
  release.
- Login rate limiting on `POST /api/auth/login`, a 12-character minimum for
  admin-provisioned passwords, and a 5 MiB bank-feed content cap.
- Sidebar and mobile-menu version badge that reads the existing system build
  label and links to Settings.
- Public install guide (`INSTALL.md`) and an agent setup runbook
  (`docs/AGENT-SETUP.md`) for a turnkey local Docker install.

### Changed

- `.gitignore` ignores `.env`, `.env.*`, editor swap files, backups, logs,
  `.DS_Store`, `*.pem`, and `*.key`.
- README names Grok Bot (Local Connectors) with the other MCP clients and
  points Quickstart at the stdio launchers.
- The web UI no longer shows the Accountant chat launcher or drawer. Local
  Accountant API and streaming endpoints remain available under the hood so
  the app stays focused on the core ledger.

## [0.1.0] - 2026-12-21

### Added

- Local-first ledger with cash-flow runway and floor projections, scheduled
  bills, and account envelopes.
- Stateless AES-GCM Privacy Gate MCP server with customer banded and windowed
  masking, personal masking, per-agent carveout policies, and a read-only
  owner stdio mode.
- Local Ollama/Qwen Accountant drawer with SSE streaming phase events, an
  unbuffered nginx proxy, and a single-retry tool-call nudge.
- Settings System status card for build commit version, build date, database
  status, and backup verification.
- Open-source public export scrubber and denylist guard.
