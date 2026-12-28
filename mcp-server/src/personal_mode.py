"""Personal NMR switch for the MCP process.

The backend owns the deployment. This process reads ``GET /health`` on
``NMR_API_BASE_URL``, or on ``http://localhost:8010`` when that variable is
unset — the same base ``server.py`` uses. Exact cents stay off when that
endpoint says customer, says anything else, or cannot be reached.

The label is cached for ``HEALTH_TTL_SECONDS``. A later customer label replaces
it. After this process has seen personal, a later failed refresh is customer.

``_env_personal`` is the historical env predicate, used only as the schema
baseline captured at import before ``capture_deployment_schema`` runs:
``NMR_DEPLOYMENT`` is the exact string ``personal``, ``ENVIRONMENT`` (stripped
and folded) is empty, test, development, or local-lab, and
``NMR_CUSTOMER_TENANT`` is unset.
"""

from __future__ import annotations

import os
import threading
import time

import httpx

DEFAULT_API_BASE_URL = "http://localhost:8010"
HEALTH_TTL_SECONDS = 15.0
_LAB_ENVIRONMENTS = frozenset({"", "test", "development", "local-lab"})
_cached_label: str | None = None
_cached_at: float | None = None
_cache_lock = threading.Lock()
# Incremented when a refresh starts. A response stores only if it is still
# the latest start, so a slow older read cannot replace a newer label.
_cache_seq = 0
# None means the output schema follows ``_env_personal`` (import and reload).
# ``note_schema_personal`` locks it to the backend label ``main`` adopted.
_schema_personal: bool | None = None


def schema_personal() -> bool:
    """Mode baked into output schemas. Env until the server adopts /health."""
    if _schema_personal is None:
        return _env_personal()
    return _schema_personal


def note_schema_personal(personal: bool) -> None:
    """Lock schema rebuilds to the backend label, not the process env."""
    global _schema_personal
    _schema_personal = personal


def clear_schema_lock() -> None:
    """Let schema rebuilds follow env again. Tests restore this."""
    global _schema_personal
    _schema_personal = None


def reset_health_cache() -> None:
    """Drop the cached /health label. Tests call this before a new response."""
    global _cached_label, _cached_at, _cache_seq
    with _cache_lock:
        _cached_label = None
        _cached_at = None
        _cache_seq += 1


def _clock() -> float:
    return time.monotonic()


def api_base_url() -> str:
    """Base URL for /health and the HTTP client. Unset matches the server default."""
    raw = (os.environ.get("NMR_API_BASE_URL") or DEFAULT_API_BASE_URL).strip()
    return raw.rstrip("/") or DEFAULT_API_BASE_URL


def _env_personal() -> bool:
    if os.environ.get("NMR_DEPLOYMENT") != "personal":
        return False
    if os.environ.get("NMR_CUSTOMER_TENANT"):
        return False
    environment = (os.environ.get("ENVIRONMENT") or "").strip().lower()
    return environment in _LAB_ENVIRONMENTS


def _fetch_health_deployment() -> str | None:
    """``personal``, ``customer``, or None when /health cannot be read."""
    try:
        response = httpx.get(f"{api_base_url()}/health", timeout=2.0)
        response.raise_for_status()
        label = response.json().get("deployment")
    except Exception:
        return None
    if label == "personal":
        return "personal"
    return "customer"


def _health_deployment() -> str:
    """Cached /health label. A failed refresh does not keep a personal label.

    The fetch runs outside the lock. Only the refresh that started last may
    store, so a slow personal response cannot overwrite a newer customer label.
    """
    global _cached_label, _cached_at, _cache_seq
    with _cache_lock:
        now = _clock()
        if (
            _cached_label is not None
            and _cached_at is not None
            and now - _cached_at < HEALTH_TTL_SECONDS
        ):
            return _cached_label
        _cache_seq += 1
        mine = _cache_seq
    fetched = _fetch_health_deployment()
    # None is a failed refresh. It is stored as customer when this refresh is
    # still the latest one.
    label = "personal" if fetched == "personal" else "customer"
    with _cache_lock:
        if mine != _cache_seq:
            if _cached_label is not None:
                return _cached_label
            return label
        _cached_label = label
        _cached_at = _clock()
        return label


def personal_deployment() -> bool:
    """True only when the backend's /health says personal."""
    return _health_deployment() == "personal"
