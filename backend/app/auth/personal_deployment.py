"""Personal NMR deployment. Off unless the process is that household.

``NMR_DEPLOYMENT`` must be the exact string ``personal``. Spaces and any other
case stay a customer deployment. Callers that need a different personal-only
behavior share ``personal_deployment()`` rather than reading the variable
themselves.

Personal mode also requires ``ENVIRONMENT`` to be empty, ``test``,
``development``, or ``local-lab`` after strip and case fold. ``production``,
``prod``, ``staging``, ``live``, and any other value refuse to boot. A set
``NMR_CUSTOMER_TENANT`` refuses personal mode as well.

It lets the automation accountant create a client account and import a bank
feed. Every other write stays refused, including a feed that would delete a
Processing row, rewrite its amount, or fulfill a planned row away.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.auth.jwt import token_is_agent
from app.committed_secrets import example_secret_in_use
from app.config import get_settings

ENV = "NMR_DEPLOYMENT"
PERSONAL = "personal"
CUSTOMER_TENANT = "NMR_CUSTOMER_TENANT"
HOUSEHOLD_OWNERS = "NMR_HOUSEHOLD_OWNERS"
# Lab and unset processes may be personal. Every other ENVIRONMENT is a customer marker.
PERSONAL_ENVIRONMENTS = frozenset({"", "test", "development", "local-lab"})

# Route callables, not their __name__. A rename does not open or close the gate.
PERSONAL_ONBOARDING_ROUTES: set[Callable[..., Any]] = set()

_log = logging.getLogger("uvicorn.error")


def mark_personal_onboarding(endpoint: Callable[..., Any]) -> Callable[..., Any]:
    """Register one route the personal automation accountant may call."""
    PERSONAL_ONBOARDING_ROUTES.add(endpoint)
    return endpoint


def personal_requested() -> bool:
    """True only for the exact enabling string. No strip and no case fold."""
    return os.environ.get(ENV) == PERSONAL


def customer_marker() -> str | None:
    """A production or customer process. Personal mode must not run there."""
    environment = (os.environ.get("ENVIRONMENT") or "").strip().lower()
    if environment not in PERSONAL_ENVIRONMENTS:
        return "ENVIRONMENT"
    tenant = os.environ.get(CUSTOMER_TENANT)
    if tenant:
        return CUSTOMER_TENANT
    return None


def personal_deployment() -> bool:
    """True only for an explicit personal deployment with no customer marker."""
    return personal_requested() and customer_marker() is None


def deployment_label() -> str:
    """``personal``, ``customer``, or ``refused`` when the two are combined."""
    if personal_requested() and customer_marker() is not None:
        return "refused"
    if personal_deployment():
        return "personal"
    return "customer"


def lab_marker_present() -> bool:
    """True when this process can see ``NMR_LAB_MARKER_PATH``.

    The default path is the Mac ParseCI directory. The API container does not
    mount it, so this check does not see a Dockerized lab. ``scripts/nmr-up.sh``
    is what keeps that host on the lab file.
    """
    raw = os.environ.get("NMR_LAB_MARKER_PATH")
    path = Path(raw) if raw else Path("/Library/Application Support/ParseCI")
    try:
        return path.is_dir()
    except OSError:
        return False


def _loopback_bind(host: str) -> bool:
    value = host.strip().lower()
    if value in {"localhost", "localhost.localdomain"}:
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def enforce_personal_bind() -> None:
    """Personal mode with a published example secret stays on loopback.

    Home wifi is ``NMR_BIND_HOST=0.0.0.0`` after those secrets are replaced.
    """
    if not personal_deployment():
        return
    host = (os.environ.get("NMR_BIND_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    if _loopback_bind(host):
        return
    if example_secret_in_use():
        raise RuntimeError(
            "personal mode refuses a non-loopback NMR_BIND_HOST while a published example "
            "secret is in use. Replace those secrets, then set NMR_BIND_HOST=0.0.0.0 for home wifi."
        )


def enforce_deployment() -> None:
    """Log the mode on uvicorn's error logger. Refuse personal mode on a customer marker."""
    label = deployment_label()
    _log.warning("deployment mode %s", label)
    if label == "refused":
        raise RuntimeError(
            "NMR_DEPLOYMENT=personal is refused while a production or customer marker is set"
        )
    if personal_deployment() and lab_marker_present():
        raise RuntimeError(
            "personal mode is refused because the lab marker is present; start with scripts/nmr-up.sh"
        )
    enforce_personal_bind()


def household_owner_usernames() -> tuple[str, ...]:
    """Exact usernames from NMR_HOUSEHOLD_OWNERS. Commas split. Spaces are not stripped."""
    raw = os.environ.get(HOUSEHOLD_OWNERS)
    if not raw:
        return ()
    return tuple(part for part in raw.split(",") if part)


def personal_onboarding_write(user: dict[str, Any], endpoint: object) -> bool:
    """The automation accountant's registered routes, personal mode only."""
    if not personal_deployment():
        return False
    if not user.get("is_automation"):
        return False
    return endpoint in PERSONAL_ONBOARDING_ROUTES


def personal_household_owner_agent(user: dict[str, Any], token: str) -> bool:
    """An owner agent, or the bootstrap admin's agent, on a personal install.

    Customer mode is not this function. Editors, viewers, automation, and any
    other admin stay refused. The bootstrap admin is the household owner.
    """
    if not personal_deployment():
        return False
    if user.get("is_automation"):
        return False
    try:
        agent = token_is_agent(token)
    except ValueError:
        return False
    if not agent:
        return False
    # A flip to personal does not upgrade a credential issued in customer mode.
    if user.get("agent_issued_deployment") != "personal":
        return False
    role = user.get("role")
    if role == "owner":
        return True
    if role not in {"admin", "super_admin"}:
        return False
    username = user.get("username")
    if not isinstance(username, str):
        return False
    return username == get_settings().default_admin_username
