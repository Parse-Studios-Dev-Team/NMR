"""NMR-428: operator script dry-run / confirm / CI guards."""

import importlib.util
import os
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "remove-import-batch.py"


def _load_script():
    loader = SourceFileLoader("remove_import_batch_script", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_request_body_is_dry_run_until_confirm() -> None:
    helper = _load_script()
    dry = helper.remove_request_body(
        account_id=12,
        import_key="demo-checking-2024-01-to-2024-12",
        occurred_on_to="2026-08-31",
        confirm=False,
    )
    assert dry == {
        "account_id": 12,
        "import_key": "demo-checking-2024-01-to-2024-12",
        "occurred_on_to": "2026-08-31",
        "confirm": False,
    }
    confirmed = helper.remove_request_body(
        account_id=12,
        import_key="demo-checking-2024-01-to-2024-12",
        occurred_on_to="2026-08-31",
        confirm=True,
    )
    assert confirmed["confirm"] is True


def test_script_requires_agent_secret() -> None:
    env = os.environ.copy()
    env.pop("NMR_AGENT_SECRET", None)
    env["NMR_API_BASE_URL"] = "http://127.0.0.1:9"
    completed = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--account-id",
            "12",
            "--import-key",
            "demo-checking-2024-01-to-2024-12",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=SCRIPT.parent,
    )
    assert completed.returncode != 0
    assert "NMR_AGENT_SECRET" in completed.stderr


def test_script_refuses_confirm_in_ci() -> None:
    env = os.environ.copy()
    env["NMR_AGENT_SECRET"] = "test-secret"
    env["NMR_API_BASE_URL"] = "http://127.0.0.1:9"
    env["CI"] = "true"
    env["REMOVE_IMPORT_BATCH_CONFIRM"] = "1"
    completed = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--account-id",
            "12",
            "--import-key",
            "demo-checking-2024-01-to-2024-12",
            "--occurred-on-to",
            "2026-08-31",
            "--confirm",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=SCRIPT.parent,
    )
    assert completed.returncode != 0
    assert "CI" in completed.stderr
