"""Committed placeholder and fixture secrets.

The settings and agent-secret checks import this module. It does not import tests.
The personal-mode check below is the same predicate as
``app.auth.personal_deployment.personal_deployment`` and is copied here so this
module does not import the settings package.
"""

from __future__ import annotations

import logging
import os
import sys

logger = logging.getLogger(__name__)

# Public stand-ins. Refused even when the process is under pytest.
SECRET_KEY_PLACEHOLDERS = frozenset(
    {
        "replace-with-at-least-32-characters-of-secret",
        "gate-only-throwaway-secret-key-not-used-anywhere-else",
        "CHANGE_ME",
        "change_me",
        "changeme",
        "nmr-local-secret-key-7f3c9a2e1b84d056",
        "nmr-local-postgres-4c8e1a6b9d02f7",
        "nmr-local-app-db-8b21e4c7a90d6f13",
        "REPLACE_ME_SECRET_KEY_AT_LEAST_32_CHARS",
        "REPLACE_ME_POSTGRES_PASSWORD_VALUE",
        "REPLACE_ME_APP_DB_PASSWORD_VALUE",
    }
)
AGENT_SECRET_PLACEHOLDERS = frozenset(
    {
        "replace-with-a-long-agent-secret",
        "gate-only-agent-secret-32chars-min",
        "nmr-local-agent-secret-3e7a1c9b5d48f0",
        "nmr-local-owner-agent-6d4f2a8c1e95b0",
        "REPLACE_ME_AGENT_SECRET_AT_LEAST_32_CHARS",
    }
)

# Previously published example values. Customer and production refuse them.
# Personal mode warns and continues, except the owner-agent example, which is
# never a usable credential.
PUBLISHED_ADMIN_PASSWORD = "REPLACE_ME_ADMIN_PASSWORD"
# Every default that has shipped as a published example. The stored-hash check
# refuses the current example and the older published passwords.
PUBLISHED_ADMIN_PASSWORDS = frozenset(
    {
        PUBLISHED_ADMIN_PASSWORD,
        "nmr-local-admin",
        "change-me-admin-password",
    }
)
PUBLISHED_EXAMPLES = frozenset(
    {
        "nmr-local-secret-key-7f3c9a2e1b84d056",
        "nmr-local-postgres-4c8e1a6b9d02f7",
        "nmr-local-app-db-8b21e4c7a90d6f13",
        "nmr-local-agent-secret-3e7a1c9b5d48f0",
        "REPLACE_ME_SECRET_KEY_AT_LEAST_32_CHARS",
        "REPLACE_ME_POSTGRES_PASSWORD_VALUE",
        "REPLACE_ME_APP_DB_PASSWORD_VALUE",
        "REPLACE_ME_AGENT_SECRET_AT_LEAST_32_CHARS",
        PUBLISHED_ADMIN_PASSWORD,
        "nmr-local-admin",
        "PxJhnyLSL4+hm0U7+f77pFW+Z2cSQ8MxwJTQHwJiCqg=",
        "UkVQTEFDRV9NRV9IQU5ETEVfS0VZXzMyX0JZVEVTISE=",
    }
)
EXAMPLE_ENV_NAMES = (
    "SECRET_KEY",
    "POSTGRES_PASSWORD",
    "NMR_APP_DB_PASSWORD",
    "NMR_AGENT_SECRET",
    "DEFAULT_ADMIN_PASSWORD",
    "DATABASE_URL",
    "TEST_DATABASE_URL",
    "NMR_HANDLE_KEYS",
    "NMR_OWNER_AGENT_SECRET",
)
OWNER_AGENT_EXAMPLE = "nmr-local-owner-agent-6d4f2a8c1e95b0"

# Committed test secrets of 32 or more characters. Allowed only under pytest.
SECRET_KEY_FIXTURES = frozenset(
    {
        "test-secret-key-for-testing-only-minimum-32-chars",
        "expiry-settings-key-not-a-placeholder",
        "pool-engine-settings-key-not-placeholder",
        "k9Qx-random-settings-key-not-placeholder",
    }
)
AGENT_SECRET_FIXTURES = frozenset(
    {
        "test-agent-shared-secret-32chars",
        "rotation-secret-a-value-0123456789ab",
        "rotation-secret-b-value-0123456789ab",
        "valid-agent-secret-value-32ch!!!",
        "valid-prev-secret-value-32ch!!!!",
        "previous-agent-secret-value-ok!!",
    }
)


def running_under_pytest() -> bool:
    """True only while this process was started under pytest. Checked at call time."""
    return "pytest" in sys.modules


def _folded(values: frozenset[str]) -> frozenset[str]:
    return frozenset(value.casefold() for value in values)


def fixture_secret_allowed() -> bool:
    """The committed-fixture exemption. Not PYTEST_CURRENT_TEST, and not ENVIRONMENT alone."""
    return os.environ.get("ENVIRONMENT") == "test" and running_under_pytest()


def _personal_process() -> bool:
    """Same predicate as ``personal_deployment``. Kept local to avoid an import cycle."""
    if os.environ.get("NMR_DEPLOYMENT") != "personal":
        return False
    if os.environ.get("NMR_CUSTOMER_TENANT"):
        return False
    environment = (os.environ.get("ENVIRONMENT") or "").strip().lower()
    return environment in {"", "test", "development", "local-lab"}


def _example_material(raw: str) -> str:
    """Handle keys are ``id:base64``. The published example is the key material."""
    stripped = raw.strip()
    if ":" in stripped and stripped.split(":", 1)[1].strip() in PUBLISHED_EXAMPLES:
        return stripped.split(":", 1)[1].strip()
    return stripped


def _example_kind(material: str) -> str | None:
    """``owner`` or ``published`` when the value is or contains a shipped secret."""
    folded = material.casefold()
    owner = OWNER_AGENT_EXAMPLE.casefold()
    if folded == owner or owner in folded:
        return "owner"
    for item in PUBLISHED_EXAMPLES:
        token = item.casefold()
        if folded == token or (len(item) >= 16 and token in folded):
            return "published"
    return None


def published_example_error(name: str, raw: str | None) -> str | None:
    """Refuse a shipped example outside personal mode. Personal mode warns.

    A URL that embeds one of those secrets counts. The owner-agent example is
    never installed. Personal mode warns and continues. The message never
    includes the value.
    """
    if raw is None or not str(raw).strip():
        return None
    kind = _example_kind(_example_material(str(raw)))
    if kind is None:
        return None
    if _personal_process():
        if kind == "owner":
            logger.warning(
                "%s is a published example secret; a per-install secret is generated instead",
                name,
            )
        else:
            logger.warning("%s is a published example secret", name)
        return None
    return f"{name} is a committed placeholder and must not be used"


def example_secret_in_use() -> bool:
    """True when any shipped example is still set in the process environment."""
    for name in EXAMPLE_ENV_NAMES:
        raw = os.environ.get(name)
        if raw and _example_kind(_example_material(str(raw))) is not None:
            return True
    return False


def validate_published_examples() -> None:
    """Customer and production refuse every shipped example. Personal mode warns."""
    errors: list[str] = []
    for name in EXAMPLE_ENV_NAMES:
        message = published_example_error(name, os.environ.get(name))
        if message is not None:
            logger.error("%s", message)
            errors.append(message)
    if errors:
        raise RuntimeError("; ".join(errors))


def secret_rule_error(
    name: str,
    raw: str,
    *,
    placeholders: frozenset[str],
    fixtures: frozenset[str],
) -> str | None:
    """None when the value may be used. The message names the variable and the rule, never the value."""
    stripped = raw.strip()
    folded = stripped.casefold()
    placeholder_hit = folded in _folded(placeholders)
    fixture_hit = folded in _folded(fixtures)
    if placeholder_hit or fixture_hit:
        if fixture_hit and not placeholder_hit and fixture_secret_allowed():
            pass
        elif folded in _folded(PUBLISHED_EXAMPLES) and _personal_process():
            logger.warning("%s is a published example secret", name)
        else:
            return f"{name} is a committed placeholder and must not be used"
    if len(stripped) < 32:
        return f"{name} must be at least 32 characters and must not be whitespace-only"
    if len(set(stripped)) == 1:
        return f"{name} must not be a single repeated character"
    return None
