"""Map MCP privacy-gate HTTP paths back to the human ledger routes mocks serve."""

from __future__ import annotations

MCP_PREFIX = "/api/mcp"


def backend_path(path: str) -> str:
    """``/api/mcp/ledger`` is the same resource as ``/api/ledger`` on the mock."""
    if path == MCP_PREFIX or path.startswith(MCP_PREFIX + "/"):
        return "/api" + path[len(MCP_PREFIX) :]
    return path
