"""Shared fixtures. Requires TEST_DATABASE_URL pointing at nmr_v2_test."""

import base64
import os
import tempfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.auth.login_rate_limit import reset_login_rate_limit

# Fixture only. Not a deployed handle key.
_HANDLE_FIXTURE_KEY = base64.b64encode(b"\x33" * 32).decode("ascii")

REQUIRED_DB_SUBSTRING = "nmr_v2_test"


def isolate_session_privacy_root() -> Path:
    """Point this suite at a fresh vault. A leftover root keeps the old key's records."""
    root = Path(tempfile.mkdtemp(prefix="nmr-backend-privacy-"))
    os.chmod(root, 0o700)
    os.environ["PARSE_PRIVACY_ROOT"] = str(root)
    os.environ["PARSE_SQLITE"] = str(root / "checkpoints.sqlite")
    return root


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "real_household_allow_list: apply NMR_HOUSEHOLD_ACCOUNT_IDS to agent reads",
    )
    isolate_session_privacy_root()

# The daily scheduled sweep writes from a background thread. Tests that want
# it call app.domain.scheduled_sweep directly.
os.environ["NMR_SCHEDULED_SWEEP"] = "off"


@pytest.fixture(autouse=True)
def _reset_login_throttle() -> None:
    reset_login_rate_limit()
    yield
    reset_login_rate_limit()


@pytest.fixture(autouse=True)
def _configured_handle_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """The privacy gate will not invent a key. Tests that seal handles supply one.

    The ledger carve-out is off unless a test sets it. An ambient shell value
    must not widen editor writes.
    """
    monkeypatch.delenv("NMR_LEDGER_WRITE_CARVEOUT", raising=False)
    monkeypatch.delenv("NMR_RECONCILE_CARVEOUT", raising=False)
    monkeypatch.delenv("NMR_FLOOR_WRITE_CARVEOUT", raising=False)
    # Personal books are opt-in. An ambient shell value must not open writes.
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.delenv("NMR_OWNER_AGENT_SECRET", raising=False)
    monkeypatch.delenv("NMR_LAB_MARKER_PATH", raising=False)
    monkeypatch.delenv("NMR_BIND_HOST", raising=False)
    import personal_mode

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
    if os.environ.get("NMR_HANDLE_KEYS") or os.environ.get("NMR_HANDLE_KEY_FILE"):
        return
    monkeypatch.setenv("NMR_HANDLE_KEYS", f"k1:{_HANDLE_FIXTURE_KEY}")
    monkeypatch.setenv("NMR_HANDLE_ACTIVE_KEY_ID", "k1")


def _test_database_url() -> str:
    url = (os.environ.get("TEST_DATABASE_URL") or "").strip()
    if not url.startswith("postgresql://"):
        pytest.fail("TEST_DATABASE_URL must be a postgresql:// URL")
    if REQUIRED_DB_SUBSTRING not in url:
        pytest.fail(f"TEST_DATABASE_URL must contain {REQUIRED_DB_SUBSTRING}")
    return url


@pytest.fixture(scope="session")
def test_database_url() -> str:
    os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-minimum-32-chars")
    os.environ.setdefault("ENVIRONMENT", "test")
    os.environ.pop("PUBLIC_REGISTRATION_ENABLED", None)
    os.environ["DATABASE_URL"] = _test_database_url()
    os.environ["DEFAULT_ADMIN_USERNAME"] = "admin"
    os.environ["DEFAULT_ADMIN_EMAIL"] = "admin@example.com"
    os.environ["DEFAULT_ADMIN_PASSWORD"] = "AdminPassword123!"
    os.environ["NMR_AGENT_SECRET"] = "test-agent-shared-secret-32chars"
    os.environ.pop("NMR_AGENT_SECRET_PREV", None)
    os.environ.setdefault("NMR_RAG_GENERATE", "off")
    return os.environ["DATABASE_URL"]


@pytest.fixture(scope="session")
def engine(test_database_url: str) -> Engine:
    from app.schema import apply_schema

    engine = create_engine(test_database_url)
    apply_schema(engine)
    return engine


@pytest.fixture
def db(engine: Engine):
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                TRUNCATE
                    revoked_access_tokens,
                    account_access_grants,
                    accountant_outbox,
                    accountant_contacts,
                    floor_opening,
                    floor_transfer_moves,
                    floor_transfers,
                    floor_policy,
                    statement_reconcile_runs,
                    statement_lines,
                    statements,
                    ledger_embeddings,
                    ledger_splits,
                    scheduled_occurrence_resolutions,
                    ledger_entries,
                    dismissed_pairs,
                    household_proposals,
                    qwen_proposals,
                    audit_log,
                    scheduled,
                    budget_envelope_assignment_history,
                    budget_envelope_adjustments,
                    budget_envelope_imprints,
                    budget_envelopes,
                    budget_months,
                    user_agent_credentials,
                    user_accounts,
                    user_debts,
                    debts,
                    category_rules,
                    categories,
                    accounts,
                    users
                RESTART IDENTITY CASCADE
                """
            )
        )
    apply = __import__("app.schema", fromlist=["apply_schema"]).apply_schema
    apply(engine)
    yield engine


@pytest.fixture(autouse=True)
def _household_allow_list_off_unless_marked(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Agent reads fail closed unless NMR_HOUSEHOLD_ACCOUNT_IDS is set.

    Tests marked ``real_household_allow_list`` run that filter. Other tests
    are about a different behavior and keep seeing the accounts they create.
    """
    if request.node.get_closest_marker("real_household_allow_list"):
        return
    from app.utils import account_access

    monkeypatch.setattr(account_access, "household_limit_active", lambda: False)


@pytest.fixture
def client(db: Engine):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client
