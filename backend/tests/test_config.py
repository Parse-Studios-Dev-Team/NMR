"""Settings defaults. Login sessions last 7 days unless the env var overrides them."""

import secrets
from pathlib import Path

import pytest

from app.auth.agent_credentials import validate_agent_secrets
from app.committed_secrets import (
    AGENT_SECRET_FIXTURES,
    OWNER_AGENT_EXAMPLE,
    PUBLISHED_ADMIN_PASSWORD,
    PUBLISHED_EXAMPLES,
    SECRET_KEY_FIXTURES,
    published_example_error,
    validate_published_examples,
)
from app.config import get_settings

_REPO = Path(__file__).resolve().parents[2]

_DATABASE = "postgresql://postgres:password@localhost:5433/nmr_v2"


def _settings_env(monkeypatch: pytest.MonkeyPatch, expire: str | None) -> None:
    monkeypatch.setenv("SECRET_KEY", secrets.token_urlsafe(32))
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    if expire is None:
        monkeypatch.delenv("ACCESS_TOKEN_EXPIRE_MINUTES", raising=False)
    else:
        monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", expire)


def test_access_token_expire_minutes_defaults_to_seven_days(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings_env(monkeypatch, None)
    assert get_settings().access_token_expire_minutes == 10080


def test_access_token_expire_minutes_blank_uses_seven_day_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _settings_env(monkeypatch, "")
    assert get_settings().access_token_expire_minutes == 10080


def test_access_token_expire_minutes_honors_explicit_value(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings_env(monkeypatch, "15")
    assert get_settings().access_token_expire_minutes == 15


_COMMITTED_SECRET_KEYS = (
    "replace-with-at-least-32-characters-of-secret",
    "gate-only-throwaway-secret-key-not-used-anywhere-else",
    "CHANGE_ME",
    "change_me",
    "changeme",
)
_CONFTEST_SECRET_KEY = "test-secret-key-for-testing-only-minimum-32-chars"
_CONFTEST_AGENT_SECRET = "test-agent-shared-secret-32chars"


def _refuse_secret_key(monkeypatch: pytest.MonkeyPatch, value: str) -> str:
    monkeypatch.setenv("SECRET_KEY", value)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(RuntimeError) as caught:
        get_settings()
    message = str(caught.value)
    assert "SECRET_KEY" in message
    assert value not in message
    return message


def test_secret_key_whitespace_padding_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    message = _refuse_secret_key(monkeypatch, " " * 32)
    assert "32" in message
    assert "whitespace" in message
    padded = _refuse_secret_key(monkeypatch, ("x" * 31) + " ")
    assert "32" in padded


def test_each_committed_secret_key_literal_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    for literal in _COMMITTED_SECRET_KEYS:
        message = _refuse_secret_key(monkeypatch, literal)
        assert "placeholder" in message


def test_conftest_placeholders_are_refused_when_environment_is_test_outside_pytest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.committed_secrets.running_under_pytest", lambda: False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("SECRET_KEY", _CONFTEST_SECRET_KEY)
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    monkeypatch.setenv("NMR_AGENT_SECRET", _CONFTEST_AGENT_SECRET)
    with pytest.raises(RuntimeError) as secret_key:
        get_settings()
    message = str(secret_key.value)
    assert "SECRET_KEY" in message
    assert "placeholder" in message
    assert _CONFTEST_SECRET_KEY not in message
    with pytest.raises(RuntimeError) as agent_secret:
        validate_agent_secrets()
    agent_message = str(agent_secret.value)
    assert "NMR_AGENT_SECRET" in agent_message
    assert "placeholder" in agent_message
    assert _CONFTEST_AGENT_SECRET not in agent_message


def test_conftest_secret_key_is_refused_outside_test(monkeypatch: pytest.MonkeyPatch) -> None:
    message = _refuse_secret_key(monkeypatch, _CONFTEST_SECRET_KEY)
    assert "placeholder" in message
    monkeypatch.setenv("ENVIRONMENT", "test")
    loaded = get_settings()
    assert loaded.secret_key == _CONFTEST_SECRET_KEY


def test_case_variant_placeholder_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    variants = (
        "Change_Me",
        "REPLACE-WITH-AT-LEAST-32-CHARACTERS-OF-SECRET",
        "REPLACE-WITH-A-LONG-AGENT-SECRET",
    )
    for variant in variants[:2]:
        message = _refuse_secret_key(monkeypatch, variant)
        assert "placeholder" in message
        assert variant not in message
        assert variant.casefold() not in message
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("SECRET_KEY", variants[1])
    with pytest.raises(RuntimeError) as still_refused:
        get_settings()
    assert "placeholder" in str(still_refused.value)
    assert variants[1] not in str(still_refused.value)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    monkeypatch.setenv("NMR_AGENT_SECRET", variants[2])
    with pytest.raises(RuntimeError) as agent_variant:
        validate_agent_secrets()
    agent_message = str(agent_variant.value)
    assert "NMR_AGENT_SECRET" in agent_message
    assert "placeholder" in agent_message
    assert variants[2] not in agent_message
    assert variants[2].casefold() not in agent_message


def test_secret_key_repeated_character_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    message = _refuse_secret_key(monkeypatch, "a" * 32)
    assert "SECRET_KEY" in message
    assert "repeated" in message
    assert "a" * 32 not in message
    padded = _refuse_secret_key(monkeypatch, (" " + ("b" * 32) + " "))
    assert "repeated" in padded
    assert "b" * 32 not in padded


_SECRET_KEY_FIXTURES = (
    "test-secret-key-for-testing-only-minimum-32-chars",
    "expiry-settings-key-not-a-placeholder",
    "pool-engine-settings-key-not-placeholder",
    "k9Qx-random-settings-key-not-placeholder",
)
_AGENT_SECRET_FIXTURES = (
    "test-agent-shared-secret-32chars",
    "rotation-secret-a-value-0123456789ab",
    "rotation-secret-b-value-0123456789ab",
    "valid-agent-secret-value-32ch!!!",
    "valid-prev-secret-value-32ch!!!!",
    "previous-agent-secret-value-ok!!",
)


def test_each_fixture_secret_is_refused_outside_the_pytest_exemption(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert set(_SECRET_KEY_FIXTURES) == set(SECRET_KEY_FIXTURES)
    assert set(_AGENT_SECRET_FIXTURES) == set(AGENT_SECRET_FIXTURES)
    for literal in _SECRET_KEY_FIXTURES:
        message = _refuse_secret_key(monkeypatch, literal)
        assert "placeholder" in message
        folded = _refuse_secret_key(monkeypatch, literal.swapcase())
        assert "placeholder" in folded
        assert literal.swapcase() not in folded
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    for literal in _AGENT_SECRET_FIXTURES:
        monkeypatch.setenv("NMR_AGENT_SECRET", literal)
        with pytest.raises(RuntimeError) as caught:
            validate_agent_secrets()
        message = str(caught.value)
        assert "NMR_AGENT_SECRET" in message
        assert "placeholder" in message
        assert literal not in message


def test_each_fixture_secret_is_allowed_under_pytest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    for literal in _SECRET_KEY_FIXTURES:
        monkeypatch.setenv("SECRET_KEY", literal)
        assert get_settings().secret_key == literal
    for literal in _AGENT_SECRET_FIXTURES:
        monkeypatch.setenv("NMR_AGENT_SECRET", literal)
        validate_agent_secrets()


# Previously published stand-in values. The repo no longer ships an env template.
_PUBLISHED_EXAMPLE_VALUES = {
    "SECRET_KEY": "REPLACE_ME_SECRET_KEY_AT_LEAST_32_CHARS",  # gitleaks:allow
    "POSTGRES_PASSWORD": "REPLACE_ME_POSTGRES_PASSWORD_VALUE",
    "NMR_APP_DB_PASSWORD": "REPLACE_ME_APP_DB_PASSWORD_VALUE",
    "DEFAULT_ADMIN_PASSWORD": PUBLISHED_ADMIN_PASSWORD,
    "DATABASE_URL": "postgresql://postgres:REPLACE_ME_POSTGRES_PASSWORD_VALUE@localhost:5433/nmr_v2",
    "TEST_DATABASE_URL": "postgresql://postgres:REPLACE_ME_POSTGRES_PASSWORD_VALUE@localhost:5433/nmr_v2_test",
    "NMR_AGENT_SECRET": "REPLACE_ME_AGENT_SECRET_AT_LEAST_32_CHARS",
    "NMR_HANDLE_KEYS": "k1:UkVQTEFDRV9NRV9IQU5ETEVfS0VZXzMyX0JZVEVTISE=",
}


def _example_values() -> dict[str, str]:
    return dict(_PUBLISHED_EXAMPLE_VALUES)


def test_published_example_secrets_are_refused_for_customer_and_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = _example_values()
    assert set(values) == set(_PUBLISHED_EXAMPLE_VALUES)
    assert not (_REPO / "".join((".env", ".example"))).exists()
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    for environment in ("production", "test"):
        monkeypatch.setenv("ENVIRONMENT", environment)
        for name, value in values.items():
            monkeypatch.setenv(name, value)
            message = published_example_error(name, value)
            assert message is not None
            assert name in message
            assert value not in message
            assert "placeholder" in message
            with pytest.raises(RuntimeError) as caught:
                validate_published_examples()
            assert value not in str(caught.value)
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("SECRET_KEY", values["SECRET_KEY"])
    with pytest.raises(RuntimeError) as production_personal:
        validate_published_examples()
    assert values["SECRET_KEY"] not in str(production_personal.value)
    message = _refuse_secret_key(monkeypatch, values["SECRET_KEY"])
    assert "placeholder" in message
    monkeypatch.setenv("NMR_AGENT_SECRET", values["NMR_AGENT_SECRET"])
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    with pytest.raises(RuntimeError) as agent:
        validate_agent_secrets()
    assert values["NMR_AGENT_SECRET"] not in str(agent.value)


def test_personal_mode_warns_for_published_examples_and_still_starts(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    values = _example_values()
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    for name, value in values.items():
        if name == "SECRET_KEY":
            continue
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("SECRET_KEY", values["SECRET_KEY"])
    with caplog.at_level("WARNING"):
        validate_published_examples()
        loaded = get_settings()
    assert loaded.secret_key == values["SECRET_KEY"]
    assert "published example secret" in caplog.text
    material = values["NMR_HANDLE_KEYS"].split(":", 1)[1]
    assert material in PUBLISHED_EXAMPLES
    assert values["SECRET_KEY"] in PUBLISHED_EXAMPLES


def test_owner_agent_example_is_refused_in_customer_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET", OWNER_AGENT_EXAMPLE)
    message = published_example_error("NMR_OWNER_AGENT_SECRET", OWNER_AGENT_EXAMPLE)
    assert message is not None
    assert OWNER_AGENT_EXAMPLE not in message
    with pytest.raises(RuntimeError) as caught:
        validate_published_examples()
    assert OWNER_AGENT_EXAMPLE not in str(caught.value)
    install = (_REPO / "INSTALL.md").read_text(encoding="utf-8")
    assert "\nNMR_OWNER_AGENT_SECRET=" not in install
    assert "\nNMR_DEPLOYMENT=" not in install
    assert not (_REPO / "".join((".env", ".example"))).exists()


def test_random_secret_key_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    key = secrets.token_urlsafe(32)
    monkeypatch.setenv("SECRET_KEY", key)
    assert get_settings().secret_key == key
