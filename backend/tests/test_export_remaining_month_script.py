"""NMR-355: local helper builds a checking-only remaining-month PDF request."""

import importlib.util
import os
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "export-remaining-month-pdf"


def _load_script():
    loader = SourceFileLoader("export_remaining_month_pdf", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_helper_selects_checking_and_omits_date_window() -> None:
    helper = _load_script()
    ids = helper.checking_account_ids(
        [
            {"id": 2, "type": "savings", "active": True},
            {"id": 1, "type": "checking", "active": True},
            {"id": 3, "type": "checking", "active": False},
            {"id": 4, "type": "cash", "active": True},
        ]
    )
    assert ids == [1]
    body = helper.export_request_body(ids)
    assert body == {"account_ids": [1], "format": "pdf"}
    assert "date_from" not in body
    assert "date_to" not in body
    assert helper.filename_from_disposition(
        'attachment; filename="nmr-snapshot-2026-09-08.pdf"'
    ) == "nmr-snapshot-2026-09-08.pdf"


def test_helper_requires_agent_secret() -> None:
    env = os.environ.copy()
    env.pop("NMR_AGENT_SECRET", None)
    env["NMR_API_BASE_URL"] = "http://127.0.0.1:9"
    completed = subprocess.run(
        [sys.executable, str(SCRIPT)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=SCRIPT.parent,
    )
    assert completed.returncode != 0
    assert "NMR_AGENT_SECRET" in completed.stderr
