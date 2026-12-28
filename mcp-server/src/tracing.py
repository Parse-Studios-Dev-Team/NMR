"""Fail-open Langfuse tracing for MCP tool calls.

Records tool name, duration, ok/error status, exception class, and bucketed
counts. Input and output are populated from the same allowlist and are never
null: tool, agent (louis, coordinator, backend, mcp), status, guard fields,
count bands (0-5, 6-10, 11-25, 26-50, 51-100, 101-500, 500+), and
amount_band when the value is already a dollar range. Zero through five
share 0-5.
Payee, prompt, memo, category, envelope, raw amounts, and any unlisted key
are dropped. The mask does not write a vault or lock file.

OTEL service.name is parse-studios-nmr-v2-mcp. service.version and the
Langfuse version/release are the git sha when NMR_GIT_SHA is 7-40 hex
digits, otherwise the literal unversioned. The caller label (default louis,
or NMR_TRACE_AGENT when it is one of the agent labels) is user.id,
session.id's prefix, a trace tag, and metadata.agent. It is a bot name,
never a household id, email, or account id. This server does not call a
model; model generations live in the backend tracer.

Keys are read at runtime from NMRV2_LANGFUSE_* env vars (see
langfuse-projects.env). They are never hardcoded or printed. If Langfuse is
missing, unconfigured, or down, the MCP server still serves tools.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
import uuid
import weakref
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any

from catalog import REGISTERED_TOOLS

USER_ID = "louis"
SERVICE_NAME = "parse-studios-nmr-v2-mcp"
_UNVERSIONED = "unversioned"
_TRACE_AGENT_ENV = "NMR_TRACE_AGENT"
_AGENTS = frozenset({"louis", "coordinator", "backend", "mcp"})
_BAND_RE = re.compile(r"^-?(?:\d+-\d+|\d+\+)$")
_BAND_EDGES = (0, 10, 50, 100, 500, 1000, 5000, 10000, 50000, 100000)

# Env var names for the NMR-V2 Langfuse project. Values are never logged.
PUBLIC_KEY_ENV = "NMRV2_LANGFUSE_PUBLIC_KEY"
SECRET_KEY_ENV = "NMRV2_LANGFUSE_SECRET_KEY"
HOST_ENV = "NMRV2_LANGFUSE_HOST"
PROJECT_ID_ENV = "NMRV2_PROJECT_ID"
PROJECTS_ENV_PATH = "LANGFUSE_PROJECTS_ENV"

_DEFAULT_HOST_LOCAL = "http://localhost:3300"
_DEFAULT_HOST_DOCKER = "http://host.docker.internal:3300"
_DEFAULT_PROJECTS_ENV = Path.home() / "parse-dev" / "langchain-poc" / "langfuse-projects.env"
_ALLOWED_ENV_KEYS = frozenset({PUBLIC_KEY_ENV, SECRET_KEY_ENV, HOST_ENV, PROJECT_ID_ENV})

# Fixed schema: payload keys cannot become arbitrary exported metadata names.
_COUNT_META_KEYS = frozenset({
    "count", "total", "has_more", "limit", "capped", "n", "ok", "errors",
    "skipped", "failed", "passed", "created", "updated", "deleted", "imported",
    "entries_count", "accounts_count", "categories_count", "rules_count",
    "transactions_count", "rows_count", "items_count", "matches_count",
    "errors_count", "envelopes_count", "scheduled_count", "upcoming_count",
    "results_count", "questions_count", "duplicates_count",
})
# Same edges as the backend chunk bands. 0, 1, and 2-5 are one band so a
# single row is never an exact count.
_COUNT_BUCKETS = ("0-5", "6-10", "11-25", "26-50", "51-100", "101-500", "500+")
_COUNT_FOLDED = frozenset({"0", "1", "2-5", "0-5"})
_ALLOWED_META_KEYS = frozenset({
    "tool", "status", "error_class", "error_code", "http_status", "http_method",
    "duration_ms", "commit", "finding_id", "environment", "module", "function",
    "route_template", "backend_phase", "guard_name", "guard_result", "reason_code",
    "agent", "amount_band",
})
_ERROR_CODES = frozenset({
    "NONE", "MAX_ENTRIES", "ACCESS_DENIED", "CONFIRM_REQUIRED", "NOT_IMPLEMENTED",
    "MONTH_CLOSE_REFUSED", "FORBIDDEN", "NOT_FOUND", "BAD_REQUEST", "UNAUTHORIZED",
    "CONFLICT", "VALIDATION_ERROR", "UNAVAILABLE", "REQUEST_FAILED",
    "SPLIT_AMOUNTS_MUST_BE_POSITIVE", "INSUFFICIENT_PERMISSIONS",
    "PRIVACY_GATE_BLOCKED", "PRIVACY_GATE_UNAVAILABLE", "PRIVACY_GATE",
})
# Identifier-shaped client text is still client text. These are schema values,
# not a lexical "looks like a token" permission to export arbitrary strings.
_TOOL_IDS = frozenset(REGISTERED_TOOLS) | {"unknown_tool"}
_ERROR_CLASSES = frozenset({
    "UnknownError", "Exception", "RuntimeError", "ValueError", "TypeError",
    "KeyError", "IndexError", "AttributeError", "OSError", "ImportError",
    "ModuleNotFoundError", "JSONDecodeError", "AssertionError",
    "GateError", "ToolCallError", "_ToolCallError", "HTTPStatusError",
    "RequestError", "ConnectError", "ConnectTimeout", "ReadTimeout",
    "WriteTimeout", "PoolTimeout", "TimeoutException", "NetworkError",
    "ReadError", "WriteError", "CloseError", "ProtocolError",
    "LocalProtocolError", "RemoteProtocolError", "ProxyError",
    "UnsupportedProtocol", "DecodingError", "TooManyRedirects",
})
_FINDING_IDS = frozenset({"MCP-D48-N1", "unknown"})
_GUARD_FUNCTIONS = {
    "guard.restore_inbound": "unmask_arguments",
    "guard.prime": "prime",
    "guard.mask_outbound": "mask_result",
}
_REASON_CODES = frozenset({
    "GUARD_PASSED", "GUARD_ERROR", "PRIVACY_GATE_BLOCKED",
    "PRIVACY_GATE_UNAVAILABLE", "PRIVACY_GATE_DISABLED",
})
# Only routes present in the client catalog. Never preserve arbitrary path segments.
_ROUTE_TEMPLATES = (
    "/api/agent/auth", "/api/auth/me", "/api/accounts", "/api/accounts/balances",
    "/api/accounts/client", "/api/accounts/bank-feed",
    "/api/accounts/{account_id}/balance", "/api/accounts/{account_id}/transactions",
    "/api/accounts/{account_id}/month-summary", "/api/accounts/{account_id}/cpa-followup",
    "/api/accounts/{account_id}/owner-questions", "/api/ledger", "/api/ledger/batch",
    "/api/ledger/categorize", "/api/ledger/import-batch/remove", "/api/ledger/dismiss-pair",
    "/api/ledger/{entry_id}", "/api/projection", "/api/projection/apply",
    "/api/projection/what-if", "/api/envelopes", "/api/envelopes/history",
    "/api/budget-months/close", "/api/scheduled", "/api/scheduled/{scheduled_id}/future",
    "/api/scheduled/{scheduled_id}",
    "/api/scheduled/occurrences/match", "/api/scheduled/occurrences/skip",
    "/api/scheduled/occurrences/unmatch", "/api/scheduled/occurrences/unskip",
    "/api/categories", "/api/categories/merge",
    "/api/category-rules", "/api/category-rules/explain", "/api/category-rules/apply",
    "/api/rag/suggest", "/api/rag/suggest-month", "/api/statements",
    "/api/export/month-package", "/api/export/month-package/send",
    "/api/privacy/status", "/api/reconciliation",
)

_session_id: str | None = None
_client: Any = None
_client_attempted = False
_client_lock = threading.Lock()
_span_exporter_for_tests: Any = None
_current: ContextVar["_SpanState | None"] = ContextVar("mcp_langfuse_span", default=None)
# Test hook receives the sanitized record; never used in production.
_record_hook: ContextVar[Any] = ContextVar("mcp_langfuse_hook", default=None)


def default_host() -> str:
    if Path("/.dockerenv").exists():
        return _DEFAULT_HOST_DOCKER
    return _DEFAULT_HOST_LOCAL


def caller_label() -> str:
    """Stable agent label. Anything else, including a person or email, is dropped."""
    raw = (os.environ.get(_TRACE_AGENT_ENV) or "").strip()
    if raw in _AGENTS:
        return raw
    return USER_ID


def service_version() -> str | None:
    """Git sha for service.version. Unlisted text is not a version."""
    sha = (os.environ.get("NMR_GIT_SHA") or "").strip()
    if re.fullmatch(r"[0-9a-fA-F]{7,40}", sha):
        return sha.lower()
    return None


def release_label() -> str:
    """Langfuse version/release. Overrides raw CI env so a canary cannot leak."""
    return service_version() or _UNVERSIONED


def observation_level(status: str) -> str:
    """Langfuse level from the tool status. ok is DEFAULT, error is ERROR."""
    if status == "error":
        return "ERROR"
    return "DEFAULT"


def session_id() -> str:
    """One id per process (one stdio connection), prefixed with the caller label."""
    global _session_id
    if _session_id is None:
        day = datetime.now().astimezone().date().isoformat()
        _session_id = f"{caller_label()}-{day}-{uuid.uuid4().hex[:8]}"
    return _session_id


def set_span_exporter_for_tests(exporter: Any) -> None:
    """Attach an OpenTelemetry span exporter. Tests only."""
    global _span_exporter_for_tests
    _span_exporter_for_tests = exporter


def reset_for_tests() -> None:
    """Drop cached client and session. Tests only."""
    global _client, _client_attempted, _session_id, _span_exporter_for_tests
    with _client_lock:
        _client = None
        _client_attempted = False
        _session_id = None
    _span_exporter_for_tests = None
    _current.set(None)
    if "langfuse" in sys.modules:
        try:
            from langfuse._client.resource_manager import LangfuseResourceManager

            LangfuseResourceManager.reset()
        except Exception:
            return


def load_nmrv2_env_from_file(path: str | Path | None = None) -> None:
    """Set NMRV2_LANGFUSE_* from a projects env file if they are not already set.

    Reads only the NMR-V2 key names. Never prints values. Missing file is a no-op.
    """
    env_path = Path(path) if path else Path(os.environ.get(PROJECTS_ENV_PATH) or _DEFAULT_PROJECTS_ENV)
    if not env_path.is_file():
        return
    try:
        text = env_path.read_text()
    except OSError:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in _ALLOWED_ENV_KEYS:
            continue
        if os.environ.get(key):
            continue
        os.environ[key] = value.strip().strip('"').strip("'")


def count_bucket(value: Any) -> str | None:
    """Count ranges. 0 through 5 share one band. Already-banded labels pass through.

    Legacy labels 0, 1, and 2-5 fold into 0-5 so a second mask cannot put an
    exact count back. True and False are 1 and 0.
    """
    if isinstance(value, str):
        if value in _COUNT_FOLDED:
            return "0-5"
        return value if value in _COUNT_BUCKETS else None
    if isinstance(value, (list, tuple)):
        value = len(value)
    if isinstance(value, bool):
        value = int(value)
    if not isinstance(value, int) or value < 0:
        return None
    if value <= 5:
        return "0-5"
    for ceiling, label in zip((10, 25, 50, 100, 500), _COUNT_BUCKETS[1:]):
        if value <= ceiling:
            return label
    return "500+"


def safe_counts(payload: Any) -> dict[str, str]:
    """Allowlisted list lengths/counts only; no values, money or dynamic keys."""
    counts: dict[str, str] = {}
    if not isinstance(payload, dict):
        return counts
    for key, value in payload.items():
        if not isinstance(key, str):
            continue
        name = f"{key}_count" if isinstance(value, list) else key
        if name in _COUNT_META_KEYS:
            bucket = count_bucket(value)
            if bucket is not None:
                counts[name] = bucket
    return counts


def route_template(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    path = value.split("?", 1)[0].split("#", 1)[0]
    if path.startswith("/api/mcp/"):
        path = "/api" + path[len("/api/mcp") :]
    for template in _ROUTE_TEMPLATES:
        # Compare static routes first so /ledger/categorize is not an entry id.
        if path == template:
            return template
    for template in _ROUTE_TEMPLATES:
        if "{" in template:
            pattern = re.sub(r"\{[^}]+\}", "[^/]+", template)
            if re.fullmatch(pattern, path):
                return template
    return None


def _as_amount_band(value: Any) -> str | None:
    """Signed dollar range. Same edges as the backend egress mask. No I/O."""
    if isinstance(value, str):
        text = value.strip()
        if _BAND_RE.fullmatch(text):
            return text
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(str(value).replace(",", "").replace("$", "").replace("\u2212", "-"))
    except (TypeError, ValueError):
        return None
    sign = "-" if number < 0 else ""
    mag = abs(number)
    for lo, hi in zip(_BAND_EDGES, _BAND_EDGES[1:]):
        if mag < hi:
            return f"{sign}{lo}-{hi}"
    return f"{sign}{_BAND_EDGES[-1]}+"


def _populated_io(value: Any, *, fallback: dict[str, Any] | None = None) -> dict[str, Any]:
    """Masked input or output. Never null, never raw client text."""
    masked = mask(data=value) if isinstance(value, dict) else None
    if masked:
        return masked
    base = {"agent": caller_label()}
    if fallback:
        base.update(fallback)
    return mask(data=base) or {"agent": caller_label()}


def mask(*, data: Any, **kwargs: Any) -> Any:
    """SDK backstop: schema allowlist, field validation and bucketed counts.

    Pure: no vault and no lock file. Unlisted keys are dropped.
    """
    del kwargs
    return _mask(data, key="")


def _mask(data: Any, key: str) -> Any:
    if key in _COUNT_META_KEYS:
        return count_bucket(data)
    if key == "":
        if isinstance(data, dict):
            masked_root: dict[str, Any] = {}
            for name, value in data.items():
                if not isinstance(name, str) or name not in _ALLOWED_META_KEYS | _COUNT_META_KEYS:
                    continue
                item = _mask(value, name)
                if item is not None:
                    masked_root[name] = item
            return masked_root
        return None
    if key not in _ALLOWED_META_KEYS:
        return None
    if key == "route_template":
        return route_template(data)
    if key == "http_status":
        return data if type(data) is int and 100 <= data < 600 else None
    if key == "duration_ms":
        return data if type(data) is int and data >= 0 else None
    allowed = {
        "environment": {"local-lab"},
        "module": {"privacy_gate", "server", "client"},
        "function": {*_GUARD_FUNCTIONS.values(), "_request", "_agent_client", "_call_tool"},
        "guard_name": set(_GUARD_FUNCTIONS),
        "guard_result": {"pass", "blocked", "error", "skipped"},
        "reason_code": _REASON_CODES,
        "backend_phase": {"auth", "request", "response", "dispatch", "handler", "privacy"},
        "status": {"ok", "error"},
        "http_method": {"GET", "POST", "PUT", "PATCH", "DELETE"},
    }
    if key in allowed:
        return data if isinstance(data, str) and data in allowed[key] else None
    if key == "error_code":
        return data if isinstance(data, str) and data in _ERROR_CODES else "REQUEST_FAILED"
    identifiers = {
        "tool": (_TOOL_IDS, "unknown_tool"),
        "error_class": (_ERROR_CLASSES, "UnknownError"),
        "finding_id": (_FINDING_IDS, "unknown"),
    }
    if key in identifiers:
        known, fallback = identifiers[key]
        return data if isinstance(data, str) and data in known else fallback
    if key == "commit":
        return data if isinstance(data, str) and re.fullmatch(r"[0-9a-fA-F]{7,40}", data) else None
    if key == "agent":
        return data if isinstance(data, str) and data in _AGENTS else None
    if key == "amount_band":
        return _as_amount_band(data)
    return None


def _trace_metadata() -> dict[str, str]:
    meta: dict[str, str] = {"environment": "local-lab", "agent": caller_label()}
    version = service_version()
    if version:
        meta["commit"] = version
    return meta


class _SafeMetadata(MutableMapping[str, Any]):
    """Non-dict storage with sanitized writes AND sanitized read snapshots.

    Unbound dict mutators cannot accept this object. Private backing-state
    tampering still cannot expose raw values through the mapping interface.
    """

    __slots__ = ("_data",)

    def __init__(self, values: Any = None) -> None:
        self._data: dict[str, Any] = {}
        self.update(values or {})

    def _snapshot(self) -> dict[str, Any]:
        try:
            return mask(data=dict(self._data)) or {}
        except Exception:
            return {}

    def __getitem__(self, key: str) -> Any:
        return self._snapshot()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._snapshot())

    def __len__(self) -> int:
        return len(self._snapshot())

    def __delitem__(self, key: str) -> None:
        del self._data[key]

    def update(self, *args: Any, **kwargs: Any) -> None:
        try:
            incoming = dict(*args, **kwargs)
            sanitized = mask(data=incoming)
        except Exception:
            # Tracing/sanitizer failure drops the write, never the tool call.
            return
        for key in incoming:
            self._data.pop(key, None)
        self._data.update(sanitized)

    def __setitem__(self, key: str, value: Any) -> None:
        self.update({key: value})

    def setdefault(self, key: str, default: Any = None) -> Any:
        if key not in self:
            self[key] = default
        return self.get(key)

    def copy(self) -> dict[str, Any]:
        return self._snapshot()

    def __or__(self, values: Any) -> dict[str, Any]:
        # A detached ordinary dict; assigning/exporting it must sanitize again.
        return {**self._snapshot(), **dict(values)}

    def __ror__(self, values: Any) -> dict[str, Any]:
        return {**dict(values), **self._snapshot()}

    def __ior__(self, values: Any) -> _SafeMetadata:
        self.update(values)
        return self


# Raw SDK callbacks are not attributes of the public facade. Weak keys release
# them with the facade; all callers must pass through its export sanitizer.
_observation_updates: weakref.WeakKeyDictionary[Any, Any] = weakref.WeakKeyDictionary()
_observation_updates_lock = threading.RLock()


class _SafeObservation:
    """Least-privilege export facade: only schema-sanitized update is exposed.

    Raw SDK events, scores, OTel setters and exception recording are deliberately
    unavailable. Do not add generic attribute delegation to this facade.
    """

    __slots__ = ("__weakref__",)

    def __init__(self, observation: Any) -> None:
        with _observation_updates_lock:
            _observation_updates[self] = observation.update

    def update(self, **kwargs: Any) -> _SafeObservation:
        try:
            attrs: dict[str, Any] = {
                "input": _populated_io(kwargs.get("input")),
                "output": _populated_io(kwargs.get("output")),
            }
            if "metadata" in kwargs:
                attrs["metadata"] = mask(data=dict(kwargs["metadata"] or {}))
            if "level" in kwargs:
                level = kwargs["level"]
                attrs["level"] = level if level in {"DEBUG", "DEFAULT", "WARNING", "ERROR"} else "DEFAULT"
            if "status_message" in kwargs:
                message = kwargs["status_message"]
                attrs["status_message"] = (
                    message if isinstance(message, str) and message in _ERROR_CLASSES | _ERROR_CODES else None
                )
            with _observation_updates_lock:
                send = _observation_updates[self]
            send(**attrs)
        except Exception:
            # A failed sanitizer/export is never a failed MCP call.
            pass
        return self


_SCORE_NAMES = frozenset({"workflow_quality", "guard_result", "backend_result", "unknown_score"})
_SCORE_COMMENTS = _REASON_CODES | _ERROR_CODES | {"redacted"}
_OBSERVATION_NAMES = (
    {f"mcp:{name}" for name in _TOOL_IDS} | {"mcp:langfuse_smoke"} | set(_GUARD_FUNCTIONS)
    | {"auth", "ledger.read", "ledger.write", "envelopes", "projection", "categorize",
       "scheduled", "reconciliation/export", "catalog"}
)
_client_calls: weakref.WeakKeyDictionary[Any, Any] = weakref.WeakKeyDictionary()
_client_calls_lock = threading.RLock()


def _score_metadata(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Scores bypass the SDK mask, so validate every permitted field ourselves."""
    value = kwargs.get("value")
    if isinstance(value, str) and value in {"low", "med", "high"}:
        category = value
    elif isinstance(value, (int, float)) and 0 <= value <= 1:
        category = "low" if value <= 1 / 3 else "med" if value <= 2 / 3 else "high"
    else:
        raise ValueError("unsupported_score_value")
    name, comment = kwargs.get("name"), kwargs.get("comment")
    return {
        "name": name if isinstance(name, str) and name in _SCORE_NAMES else "unknown_score",
        "comment": comment if isinstance(comment, str) and comment in _SCORE_COMMENTS else "redacted",
        "value": category,
        "data_type": "CATEGORICAL",
        "metadata": mask(data=dict(kwargs.get("metadata") or {})),
    }


class _SafeClient:
    """The only SDK client exposed by this module; never delegate arbitrary APIs.

    Scores are bound to the active tool's SDK context, not caller-provided IDs.
    This protects clients obtained before entering tool_span as well as inside it.
    """

    __slots__ = ("__weakref__",)

    def __init__(self, client: Any) -> None:
        with _client_calls_lock:
            _client_calls[self] = {
                name: getattr(client, name, None) for name in (
                    "start_as_current_observation", "flush", "score_current_span", "score_current_trace",
                )
            }

    @contextmanager
    def start_as_current_observation(self, *, name: str, as_type: str = "span", **kwargs: Any) -> Iterator[_SafeObservation]:
        # No raw SDK observation, caller payload, or arbitrary name escapes here.
        attrs = {
            "name": name if isinstance(name, str) and name in _OBSERVATION_NAMES else "unknown_observation",
            "as_type": as_type if isinstance(as_type, str) and as_type in {"tool", "span", "generation"} else "span",
            "input": _populated_io(kwargs.get("input")),
            "output": _populated_io(kwargs.get("output")),
        }
        if attrs["as_type"] == "generation":
            model = kwargs.get("model")
            if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", model):
                attrs["model"] = model
            usage = kwargs.get("usage_details")
            if isinstance(usage, dict):
                exact = {
                    key: value for key, value in usage.items()
                    if key in {"input", "output", "prompt_tokens", "completion_tokens"}
                    and type(value) is int and value >= 0
                }
                if exact:
                    attrs["usage_details"] = exact
        if "metadata" in kwargs:
            attrs["metadata"] = mask(data=dict(kwargs["metadata"] or {}))
        with _client_calls_lock:
            start = _client_calls[self]["start_as_current_observation"]
        cm = start(**attrs)
        observation = cm.__enter__()
        try:
            yield _SafeObservation(observation)
        finally:
            try:
                # Do not give the SDK body exceptions/messages to auto-capture.
                cm.__exit__(None, None, None)
            except Exception:
                pass

    def _score(self, helper: str, kwargs: dict[str, Any]) -> None:
        if _current.get() is None:
            raise RuntimeError("score_requires_tool_span")
        safe = _score_metadata(kwargs)
        with _client_calls_lock:
            send = _client_calls[self][helper]
        if not callable(send):
            raise RuntimeError("score_helper_unavailable")
        try:
            send(**safe)
        except Exception:
            pass

    def score_current_span(self, **kwargs: Any) -> None:
        self._score("score_current_span", kwargs)

    def score_current_trace(self, **kwargs: Any) -> None:
        self._score("score_current_trace", kwargs)

    def create_score(self, **kwargs: Any) -> None:
        # Arbitrary IDs/config/session/environment fields are never forwarded.
        self._score("score_current_span", kwargs)

    def score(self, **kwargs: Any) -> None:
        self.create_score(**kwargs)

    def flush(self) -> None:
        try:
            with _client_calls_lock:
                flush = _client_calls[self]["flush"]
            if flush is not None:
                flush()
        except Exception:
            pass


class _SpanState:
    __slots__ = ("__observation", "_metadata", "tool", "agent", "routes", "started", "finished", "record")

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "_metadata":
            value = _SafeMetadata(value)
        object.__setattr__(self, name, value)

    def __init__(
        self,
        observation: Any | None,
        tool: str,
        started: float,
        metadata: dict[str, Any] | None = None,
        *,
        agent: str | None = None,
    ) -> None:
        self.observation = observation
        self.tool = tool
        self.agent = agent if isinstance(agent, str) and agent in _AGENTS else caller_label()
        self.routes: set[str] = set()
        self.started = started
        self.finished = False
        self.metadata = metadata or {}
        self.record: dict[str, Any] = {
            "tool": tool,
            "status": "ok",
            "error_class": None,
            "error_code": None,
            "http_status": None,
            "duration_ms": 0,
            **_trace_metadata(),
        }

    def note_route(self, route: str | None) -> None:
        """Keep one allowlisted route template. Two different templates drop it."""
        template = route_template(route) if isinstance(route, str) else None
        if not template:
            return
        self.routes.add(template)
        if len(self.routes) == 1:
            self.metadata["route_template"] = template
        else:
            self.metadata["route_template"] = ""

    @property
    def observation(self) -> _SafeObservation | None:
        observation = self.__observation
        if observation is not None and type(observation) is not _SafeObservation:
            # Revalidate even if a caller bypassed the normal property setter.
            observation = _SafeObservation(observation)
            self.__observation = observation
        return observation

    @observation.setter
    def observation(self, value: Any) -> None:
        self.__observation = (
            value if value is None or type(value) is _SafeObservation else _SafeObservation(value)
        )

    @property
    def metadata(self) -> _SafeMetadata:
        if type(self._metadata) is not _SafeMetadata:
            self._metadata = self._metadata
        return self._metadata

    @metadata.setter
    def metadata(self, values: Any) -> None:
        self._metadata = values

    def finish_ok(self, payload: Any = None) -> None:
        self._finish("ok", payload=payload)

    def finish_error(
        self,
        error_class: str,
        *,
        error_code: str | None = None,
        http_status: int | None = None,
        payload: Any = None,
    ) -> None:
        self._finish(
            "error",
            payload=payload,
            error_class=error_class,
            error_code=error_code,
            http_status=http_status,
        )

    def _finish(self, status: str, **kwargs: Any) -> None:
        try:
            self._finish_record(status, **kwargs)
        except Exception:
            self.finished = True

    def _finish_record(
        self,
        status: str,
        *,
        payload: Any = None,
        error_class: str | None = None,
        error_code: str | None = None,
        http_status: int | None = None,
    ) -> None:
        if self.finished:
            return
        self.finished = True
        duration_ms = max(0, int(round((time.perf_counter() - self.started) * 1000)))
        record: dict[str, Any] = {
            **self.metadata,
            "tool": self.tool,
            "status": status,
            "duration_ms": duration_ms,
            **_trace_metadata(),
        }
        if error_class:
            record["error_class"] = _token(error_class)
        if isinstance(error_code, str) and error_code:
            record["error_code"] = _token(error_code)
        if isinstance(http_status, int) and 100 <= http_status < 600:
            record["http_status"] = http_status
        record.update(safe_counts(payload))
        record = mask(data=record)
        self.record = record
        hook = _record_hook.get()
        if hook is not None:
            try:
                hook(dict(record))
            except Exception:
                pass
        if self.observation is None:
            return
        try:
            level = observation_level(status)
            status_message = record.get("error_class") if status == "error" else None
            io = {
                "tool": self.tool,
                "agent": self.agent,
                "status": status,
                **safe_counts(payload),
            }
            if record.get("error_class"):
                io["error_class"] = record.get("error_class")
            if record.get("error_code"):
                io["error_code"] = record.get("error_code")
            self.observation.update(
                input=io,
                output=io,
                metadata=mask(data=record),
                level=level,
                status_message=status_message,
            )
        except Exception:
            return


def _token(value: str) -> str:
    text = value.strip()
    if not text or " " in text or not text.isascii() or len(text) > 80:
        return "redacted"
    return text


def get_client() -> Any | None:
    """Lazy guarded SDK client. None when tracing is off or cannot start."""
    global _client, _client_attempted
    with _client_lock:
        if _client_attempted:
            return _client
        _client_attempted = True
        try:
            # Launchers export NMRV2_* into the process. Load from a projects
            # file only when LANGFUSE_PROJECTS_ENV is set, so unit tests and a
            # bare `python src/server.py` cannot pick up lab keys by accident.
            if os.environ.get(PROJECTS_ENV_PATH):
                load_nmrv2_env_from_file()
            public_key = os.environ.get(PUBLIC_KEY_ENV) or ""
            secret_key = os.environ.get(SECRET_KEY_ENV) or ""
            if not public_key or not secret_key:
                _client = None
                return None
            host = os.environ.get(HOST_ENV) or default_host()
            # Same lazy import as Langfuse: a missing SDK must not stop the server.
            from langfuse import Langfuse
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider

            version = release_label()
            provider = TracerProvider(resource=Resource.create({
                "service.name": SERVICE_NAME,
                "service.version": version,
            }))
            sdk_kwargs: dict[str, Any] = {
                "public_key": public_key,
                "secret_key": secret_key,
                "base_url": host,
                "host": host,
                "timeout": 2,
                "tracing_enabled": True,
                "flush_interval": 1.0,
                "environment": "local-lab",
                "release": version,
                "mask": mask,
                "tracer_provider": provider,
            }
            if _span_exporter_for_tests is not None:
                sdk_kwargs["span_exporter"] = _span_exporter_for_tests
            _client = _SafeClient(Langfuse(**sdk_kwargs))
        except Exception:
            _client = None
        return _client


def current_span() -> _SpanState | None:
    return _current.get()


def finish_ok(payload: Any = None) -> None:
    span = _current.get()
    if span is not None:
        span.finish_ok(payload)


def finish_error(
    error_class: str,
    *,
    error_code: str | None = None,
    http_status: int | None = None,
    payload: Any = None,
) -> None:
    span = _current.get()
    if span is not None:
        span.finish_error(
            error_class,
            error_code=error_code,
            http_status=http_status,
            payload=payload,
        )


@contextmanager
def tool_span(name: str) -> Iterator[_SpanState]:
    """Wrap one tool call. Fail-open: errors here never raise to the caller."""
    name = name if name in REGISTERED_TOOLS or name == "langfuse_smoke" else "unknown_tool"
    agent = caller_label()
    state = _SpanState(None, name, time.perf_counter(), agent=agent)
    token = _current.set(state)
    observation_cm = None
    attr_cm = None
    try:
        try:
            client = get_client()
        except Exception:
            client = None
        if client is not None:
            try:
                from langfuse import propagate_attributes

                seeded = {"tool": name, "agent": agent, "status": "ok"}
                # Enter propagation before the observation so the root span,
                # and every child, is created with user, session, and tags.
                attr_cm = propagate_attributes(
                    user_id=agent,
                    session_id=session_id(),
                    trace_name=f"mcp:{name}",
                    tags=[agent],
                    version=release_label(),
                    metadata=_trace_metadata() or None,
                )
                attr_cm.__enter__()
                observation_cm = client.start_as_current_observation(
                    name=f"mcp:{name}",
                    as_type="tool",
                    input=seeded,
                    output=seeded,
                    metadata={"tool": name, "agent": agent, "status": "ok"},
                )
                state.observation = observation_cm.__enter__()
            except Exception:
                state.observation = None
        # Clock the tool body, not Langfuse client setup.
        state.started = time.perf_counter()
        try:
            yield state
        except Exception as exc:
            if not state.finished:
                state.finish_error(type(exc).__name__)
            raise
        finally:
            if not state.finished:
                state.finish_ok()
    finally:
        try:
            if attr_cm is not None:
                attr_cm.__exit__(None, None, None)
        except Exception:
            pass
        try:
            if observation_cm is not None:
                observation_cm.__exit__(None, None, None)
        except Exception:
            pass
        _current.reset(token)
        try:
            flush(wait=0.05)
        except Exception:
            pass


@contextmanager
def _child_span(name: str, metadata: dict[str, Any]) -> Iterator[_SpanState]:
    """A child of the active tool. Telemetry errors never change tool behavior."""
    parent = _current.get()
    state = _SpanState(None, parent.tool if parent else name, time.perf_counter(), metadata)
    cm = None
    try:
        if parent is not None and parent.observation is not None:
            try:
                client = get_client()
                cm = client.start_as_current_observation(
                    name=name, as_type="span", input=metadata, output=metadata,
                )
                state.observation = cm.__enter__()
            except Exception:
                cm = None
                state.observation = None
        try:
            yield state
        except Exception as exc:
            state.finish_error(type(exc).__name__, error_code="REQUEST_FAILED")
            raise
        finally:
            if not state.finished:
                state.finish_ok()
    finally:
        if cm is not None:
            try:
                cm.__exit__(None, None, None)
            except Exception:
                pass


@contextmanager
def guard_span(name: str, *, enabled: bool, blocked_errors: tuple[type[Exception], ...]) -> Iterator[None]:
    """Static guard location/result only. Never export GateError.body or messages."""
    metadata = {
        "module": "privacy_gate", "function": _GUARD_FUNCTIONS[name],
        "backend_phase": "privacy", "guard_name": name,
        "guard_result": "pass" if enabled else "skipped",
        "reason_code": "GUARD_PASSED" if enabled else "PRIVACY_GATE_DISABLED",
    }
    with _child_span(name, metadata) as state:
        try:
            yield
        except Exception as exc:
            reason = "GUARD_ERROR"
            result = "error"
            if isinstance(exc, blocked_errors):
                code = getattr(exc, "body", {}).get("error")
                if code == "privacy_gate_blocked":
                    result, reason = "blocked", "PRIVACY_GATE_BLOCKED"
                elif code == "privacy_gate_unavailable":
                    reason = "PRIVACY_GATE_UNAVAILABLE"
            state.metadata.update(guard_result=result, reason_code=reason)
            state.finish_error(type(exc).__name__, error_code=reason if reason in _ERROR_CODES else "REQUEST_FAILED")
            raise


def backend_name(route: str, method: str) -> str:
    template = route_template(route) or ""
    if template in {"/api/agent/auth", "/api/auth/me"}:
        return "auth"
    if template.startswith(("/api/categor", "/api/rag/")) or template == "/api/ledger/categorize":
        return "categorize"
    if template.startswith(("/api/envelopes", "/api/budget-months")):
        return "envelopes"
    if template.startswith("/api/projection"):
        return "projection"
    if template.startswith("/api/scheduled"):
        return "scheduled"
    if template.startswith(("/api/reconciliation", "/api/export")) or template.endswith("/cpa-followup"):
        return "reconciliation/export"
    return "ledger.read" if method == "GET" else "ledger.write"


@contextmanager
def backend_span(name: str, *, route: str | None = None, method: str | None = None,
                 module: str = "client", function: str = "_request") -> Iterator[_SpanState]:
    template = route_template(route) if isinstance(route, str) else None
    parent = _current.get()
    if parent is not None:
        parent.note_route(template)
    metadata = {"module": module, "function": function, "backend_phase": "request",
                "route_template": template, "http_method": method, "error_code": "NONE"}
    with _child_span(name, metadata) as state:
        yield state


def flush(*, wait: float = 0.05) -> None:
    """Flush in a daemon thread so a hung Langfuse host cannot block the server."""
    client = _client
    if client is None:
        return

    def _run() -> None:
        try:
            client.flush()
        except Exception:
            return

    thread = threading.Thread(target=_run, name="mcp-langfuse-flush", daemon=True)
    thread.start()
    if wait > 0:
        thread.join(timeout=wait)


def emit_smoke_span(tool: str = "langfuse_smoke") -> dict[str, Any]:
    """Write one privacy-safe span for a standalone smoke check. No payload."""
    with tool_span(tool) as span:
        span.finish_ok({"entries": [], "total": 0})
    flush(wait=8.0)
    return dict(span.record)
