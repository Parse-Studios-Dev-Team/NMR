# Lab helpers. Pre-review (gate + frontend + MCP) is required before code review.
.PHONY: gate gate-rev pre-review smoke gate-hooks mcp-test

gate:            ## gate this working tree (throwaway postgres + backend, flow, pytest)
	./scripts/gate.sh

gate-rev:        ## gate a commit without checking it out: make gate-rev REV=<sha>
	./scripts/gate.sh --rev $(REV)

pre-review:      ## three suites on one SHA: make pre-review REV=<sha>
	@if [ -n "$(REV)" ]; then ./scripts/pre-review.sh --rev $(REV); else ./scripts/pre-review.sh; fi

smoke:           ## read-only forecast smoke against the live lab backend (8010)
	/opt/homebrew/bin/python3 scripts/forecast_smoke.py

gate-hooks:      ## install the pre-merge-commit and pre-push gate hooks
	./scripts/install-gate-hooks.sh

mcp-test:        ## run mcp-server tests from the repo root
	cd mcp-server && python3 -m pytest
