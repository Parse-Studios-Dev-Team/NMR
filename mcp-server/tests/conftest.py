"""A configured handle key for the suite. Tests that remove it must say so.

The bytes are a fixture, not a deployed secret.
"""

from __future__ import annotations

import base64
import importlib
import os

import catalog
import local_read
import output_schemas
import personal_mode
import privacy_gate
import pytest
from server import _OUTPUT_SCHEMA_ATTRS

_FIXTURE_KEY = base64.b64encode(b"\x33" * 32).decode("ascii")


def _restore_deployment_schema() -> None:
    """Undo health adoption so the next test sees the env baseline again."""
    personal_mode.clear_schema_lock()
    personal_mode.reset_health_cache()
    privacy_gate._PERSONAL_AT_IMPORT = personal_mode._env_personal()
    rebuilt = importlib.reload(output_schemas)
    for spec in catalog.TOOL_CATALOG:
        attr = _OUTPUT_SCHEMA_ATTRS.get(spec["name"])
        if attr is not None:
            spec["outputSchema"] = getattr(rebuilt, attr)


@pytest.fixture(autouse=True)
def _configured_handle_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NMR_RECONCILE_CARVEOUT", raising=False)
    # Personal books are opt-in. An ambient shell value must not change egress.
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.delenv("NMR_API_BASE_URL", raising=False)
    personal_mode.reset_health_cache()

    def _echo_health(url: str, timeout: float = 2.0) -> object:
        del url, timeout

        class _Response:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict[str, str]:
                label = "personal" if personal_mode._env_personal() else "customer"
                return {"status": "ok", "deployment": label}

        return _Response()

    monkeypatch.setattr(personal_mode.httpx, "get", _echo_health)
    local_read.note_transport(None)
    if not (os.environ.get("NMR_HANDLE_KEYS") or os.environ.get("NMR_HANDLE_KEY_FILE")):
        monkeypatch.setenv("NMR_HANDLE_KEYS", f"k1:{_FIXTURE_KEY}")
        monkeypatch.setenv("NMR_HANDLE_ACTIVE_KEY_ID", "k1")
    # Restore after monkeypatch has put the env back to the suite baseline.
    _restore_deployment_schema()
    yield
