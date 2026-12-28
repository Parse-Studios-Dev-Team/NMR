"""Fail-open Langfuse tracing for backend RAG, LLM, and embedder calls.

Input and output are populated from an allowlist and nothing else. Kept fields:
operation, model, agent (louis, coordinator, backend, mcp), environment, project,
status, error_class, chunk_count, item_count, score, amount_band, category,
envelope, memo, and messages. category, envelope, memo, and message content are
the placeholder "masked". One message is kept per role. chunk_count and
item_count are bands (0 through 5 share 0-5). score is low, med, or high.
amount_band is a signed dollar range; the amount key is dropped. payee, prompt,
ids, vectors, and any unlisted key are dropped. The mask does not write files
or touch the privacy-gate vault.

Model calls (llm.generate, llm.warm, embedder.embed) are Langfuse generations.
usage_details carries exact token counts when the provider reports them: input
and prompt_tokens from prompt_eval_count, and, for chat, output and
completion_tokens from eval_count. Embeddings omit output tokens. Metadata
token fields stay banded. One generation per batch; a nested call of the same
operation forwards usage onto that generation.

OTEL service.name is parse-studios-nmr-v2. Generations are tagged with
user_id and metadata.agent "backend" (a service name, never a household id).

Keys are read at runtime from NMRV2_LANGFUSE_PUBLIC_KEY, NMRV2_LANGFUSE_SECRET_KEY,
and NMRV2_LANGFUSE_HOST. They are never printed. The host defaults to
http://127.0.0.1:3300. Missing keys, a missing SDK, or an unreachable host leave
the AI call unchanged. The SDK import stays in this module so a missing package
cannot stop the API. This module does not change the privacy gate.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from app.domain.egress_mask import amount_band

# The SDK is imported only when keys are present. Importing it attaches a
# handler to the httpx logger, so a missing or unused package must not load
# during ordinary API requests or the test suite.
_Langfuse: Any = None

PROJECT_NAME = "NMR-V2"
PUBLIC_KEY_ENV = "NMRV2_LANGFUSE_PUBLIC_KEY"
SECRET_KEY_ENV = "NMRV2_LANGFUSE_SECRET_KEY"
HOST_ENV = "NMRV2_LANGFUSE_HOST"
_DEFAULT_HOST = "http://127.0.0.1:3300"
SERVICE_NAME = "parse-studios-nmr-v2"
AGENT_NAME = "backend"

_OPERATIONS = frozenset({
    "rag.retrieve",
    "rag.suggest",
    "llm.generate",
    "llm.warm",
    "embedder.embed",
})
_GENERATION_OPS = frozenset({"llm.generate", "llm.warm", "embedder.embed"})
_AGENTS = frozenset({"louis", "coordinator", "backend", "mcp"})
_ROLES = ("system", "user", "assistant")
_TEXT_KEYS = frozenset({"category", "envelope", "memo"})
_MONEY_KEYS = frozenset({
    "amount", "available", "projected", "assigned", "remaining", "spent",
    "income", "balance", "paid", "budgeted",
})
_BAND_RE = re.compile(r"^-?(?:\d+-\d+|\d+\+)$")
_BLOCKED_NAMES = frozenset({
    "/health",
    "health",
    "get_health",
    "get_auth_status",
    "auth_status",
    "auth-status",
    "/api/auth/me",
    "/api/agent/auth",
})
_STATUSES = frozenset({"ok", "error"})
_LEVELS = frozenset({"DEBUG", "DEFAULT", "WARNING", "ERROR"})
_ENVIRONMENTS = frozenset({"local-lab", "production", "staging", "test", "gate"})
_TOKEN_KEYS = frozenset({"prompt_tokens", "completion_tokens"})
_COUNT_BUCKETS = ("0", "1", "2-5", "6-10", "11-25", "26-50", "51-100", "101-500", "500+")
_CHUNK_BUCKETS = ("0-5", "6-10", "11-25", "26-50", "51-100", "101-500", "500+")
# Exact 0 and 1 used to be their own labels. They fold into the lowest chunk band.
_CHUNK_FOLDED = frozenset({"0", "1", "2-5", "0-5"})
_META_KEYS = frozenset({
    "operation",
    "status",
    "error_class",
    "duration_ms",
    "model",
    "prompt_tokens",
    "completion_tokens",
    "chunk_count",
    "score",
    "environment",
    "project",
    "agent",
    "item_count",
    "amount_band",
    "messages",
    "category",
    "envelope",
    "memo",
})
_ERROR_CLASSES = frozenset({
    "UnknownError",
    "Exception",
    "RuntimeError",
    "ValueError",
    "TypeError",
    "KeyError",
    "IndexError",
    "AttributeError",
    "OSError",
    "ImportError",
    "ModuleNotFoundError",
    "ConnectionError",
    "TimeoutError",
    "JSONDecodeError",
    "AssertionError",
    "HTTPError",
    "HTTPStatusError",
    "RequestError",
    "ConnectError",
    "ConnectTimeout",
    "ReadTimeout",
    "WriteTimeout",
    "PoolTimeout",
    "TimeoutException",
    "RemoteProtocolError",
    "ReadError",
    "WriteError",
    "NetworkError",
    "ProtocolError",
    "LocalProtocolError",
    "ProxyError",
    "UnsupportedProtocol",
    "DecodingError",
    "TooManyRedirects",
    "EmbeddingModelUnavailable",
    "EmbeddingProviderRefused",
    "RagUnavailable",
})
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")

_client: Any = None
_client_attempted = False
_client_lock = threading.Lock()
# Operations with a span already open. A nested call does not start another trace.
_open_ops: ContextVar[frozenset[str]] = ContextVar("nmr_langfuse_open_ops", default=frozenset())
_active_span: ContextVar["_Span | None"] = ContextVar("nmr_langfuse_active_span", default=None)
# Tests attach an in-memory exporter here. Production leaves it unset.
_span_exporter_for_tests: Any = None


def default_host() -> str:
    return _DEFAULT_HOST


def set_span_exporter_for_tests(exporter: Any) -> None:
    """Attach an OpenTelemetry span exporter. Tests only."""
    global _span_exporter_for_tests
    _span_exporter_for_tests = exporter


def reset_for_tests() -> None:
    """Drop the cached client. Tests only."""
    global _client, _client_attempted, _span_exporter_for_tests
    with _client_lock:
        _client = None
        _client_attempted = False
    _span_exporter_for_tests = None
    _open_ops.set(frozenset())
    _active_span.set(None)
    if "langfuse" in sys.modules:
        try:
            from langfuse._client.resource_manager import LangfuseResourceManager

            LangfuseResourceManager.reset()
        except Exception:
            return


def environment_name() -> str:
    raw = (os.environ.get("ENVIRONMENT") or "").strip().lower()
    if raw in _ENVIRONMENTS:
        return raw
    return "local-lab"


def count_bucket(value: Any) -> str | None:
    """Fixed count ranges. Already-bucketed labels pass through unchanged."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        return value if value in _COUNT_BUCKETS else None
    if isinstance(value, (list, tuple)):
        value = len(value)
    if not isinstance(value, int) or value < 0:
        return None
    for ceiling, label in zip((0, 1, 5, 10, 25, 50, 100, 500), _COUNT_BUCKETS):
        if value <= ceiling:
            return label
    return "500+"


def chunk_bucket(value: Any) -> str | None:
    """Chunk ranges. 0 through 5 share one band so a single row is not exact."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        if value in _CHUNK_FOLDED:
            return "0-5"
        return value if value in _CHUNK_BUCKETS else None
    if isinstance(value, (list, tuple)):
        value = len(value)
    if not isinstance(value, int) or value < 0:
        return None
    if value <= 5:
        return "0-5"
    for ceiling, label in zip((10, 25, 50, 100, 500), _CHUNK_BUCKETS[1:]):
        if value <= ceiling:
            return label
    return "500+"


def score_band(value: Any) -> str | None:
    """low / med / high. Same edges as the privacy gate. Never the raw score."""
    if isinstance(value, str):
        stripped = value.strip().lower()
        if stripped in {"low", "med", "high"}:
            return stripped
        if stripped.endswith("%"):
            stripped = stripped[:-1]
        text = stripped
    else:
        text = str(value)
    try:
        number = float(text.strip())
    except (TypeError, ValueError):
        return None
    if number > 1:
        number = number / 100.0
    if number < 0:
        return None
    if number < 0.40:
        return "low"
    if number < 0.75:
        return "med"
    return "high"


def mask(*, data: Any, **kwargs: Any) -> Any:
    """Allowlist for anything that might leave the process toward Langfuse.

    Pure: no files, no vault, no lock. Unlisted keys are dropped. Money keys
    become one amount_band. Free text, category names, and envelope names
    become the placeholder "masked".
    """
    del kwargs
    if not isinstance(data, dict):
        return None
    masked: dict[str, Any] = {}
    for key, value in data.items():
        if not isinstance(key, str):
            continue
        if key in _MONEY_KEYS:
            band = _as_amount_band(value)
            if band is not None:
                masked["amount_band"] = band
            continue
        if key not in _META_KEYS:
            continue
        item = _mask_value(key, value)
        if item is not None:
            masked[key] = item
    return masked


def _as_amount_band(value: Any) -> str | None:
    if isinstance(value, str):
        text = value.strip()
        if _BAND_RE.fullmatch(text):
            return text
    if isinstance(value, bool) or value is None:
        return None
    band = amount_band(value)
    if band == "unknown":
        return None
    return band


def _mask_messages(value: Any) -> list[dict[str, str]] | None:
    if not isinstance(value, list):
        return None
    roles: list[str] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        if role in _ROLES and role not in roles:
            roles.append(role)
    if not roles:
        return None
    return [{"role": role, "content": "masked"} for role in roles]


def _mask_value(key: str, value: Any) -> Any:
    if key in {"chunk_count", "item_count"}:
        return chunk_bucket(value)
    if key in _TOKEN_KEYS:
        return count_bucket(value)
    if key == "score":
        return score_band(value)
    if key == "duration_ms":
        return value if type(value) is int and value >= 0 else None
    if key == "status":
        return value if isinstance(value, str) and value in _STATUSES else None
    if key == "operation":
        return value if isinstance(value, str) and value in _OPERATIONS else None
    if key == "project":
        return PROJECT_NAME if value == PROJECT_NAME else None
    if key == "environment":
        return value if isinstance(value, str) and value in _ENVIRONMENTS else None
    if key == "error_class":
        return value if isinstance(value, str) and value in _ERROR_CLASSES else "UnknownError"
    if key == "model":
        return accept_model(value)
    if key == "agent":
        return value if isinstance(value, str) and value in _AGENTS else None
    if key in _TEXT_KEYS:
        return None if value is None else "masked"
    if key == "amount_band":
        return _as_amount_band(value)
    if key == "messages":
        return _mask_messages(value)
    return None


def accept_model(value: Any) -> str | None:
    """A model id token. Free text and blanks are dropped."""
    if isinstance(value, str) and _MODEL_RE.fullmatch(value) and " " not in value:
        return value
    return None


def reported_model(reported: Any, requested: Any, corpus: str) -> str | None:
    """Prefer the server's model name unless that string is client text."""
    requested_ok = accept_model(requested)
    if isinstance(reported, str) and reported and reported not in (corpus or ""):
        accepted = accept_model(reported)
        if accepted:
            return accepted
    return requested_ok


def _exact_usage(value: Any) -> dict[str, int] | None:
    """Token counts only. Strings, money, and unknown keys are dropped."""
    if not isinstance(value, dict):
        return None
    usage: dict[str, int] = {}
    for key in ("input", "output", "prompt_tokens", "completion_tokens"):
        item = value.get(key)
        if type(item) is int and item >= 0:
            usage[key] = item
    return usage or None


def _populated(value: Any) -> dict[str, Any]:
    """A non-empty allowlisted object. Never null."""
    masked = mask(data=value) if isinstance(value, dict) else None
    if masked:
        return masked
    fallback = mask(data={"agent": AGENT_NAME, "project": PROJECT_NAME})
    return fallback or {"agent": AGENT_NAME}


def _trace_blocked(operation: str) -> bool:
    if not isinstance(operation, str):
        return True
    token = operation.strip().lower()
    if token in _BLOCKED_NAMES:
        return True
    if "auth" in token and "status" in token:
        return True
    return operation not in _OPERATIONS


class _NullSpan:
    def observe(
        self,
        *,
        chunk_count: Any = None,
        prompt_tokens: Any = None,
        completion_tokens: Any = None,
        score: Any = None,
        input: Any = None,
        output: Any = None,
    ) -> None:
        del chunk_count, prompt_tokens, completion_tokens, score, input, output

    def note_model(self, model: Any) -> None:
        del model

    def finish_error(self, error_class: str) -> None:
        del error_class

    def finish_ok(self) -> None:
        return None


class _ForwardSpan:
    """Nested work of an open operation. Usage joins that one generation."""

    __slots__ = ("_outer",)

    def __init__(self, outer: "_Span") -> None:
        self._outer = outer

    def observe(
        self,
        *,
        chunk_count: Any = None,
        prompt_tokens: Any = None,
        completion_tokens: Any = None,
        score: Any = None,
        input: Any = None,
        output: Any = None,
    ) -> None:
        del chunk_count, input, output
        self._outer.observe(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            score=score,
        )

    def note_model(self, model: Any) -> None:
        self._outer.note_model(model)

    def finish_error(self, error_class: str) -> None:
        del error_class

    def finish_ok(self) -> None:
        return None


class _SafeObservation:
    """Only a sanitized update is exposed. Input and output are masked."""

    __slots__ = ("_update",)

    def __init__(self, observation: Any) -> None:
        self._update = observation.update

    def update(self, **kwargs: Any) -> None:
        try:
            attrs: dict[str, Any] = {
                "input": _populated(kwargs.get("input")),
                "output": _populated(kwargs.get("output")),
            }
            if "metadata" in kwargs:
                attrs["metadata"] = mask(data=dict(kwargs.get("metadata") or {}))
            if "level" in kwargs:
                level = kwargs["level"]
                attrs["level"] = level if level in _LEVELS else "DEFAULT"
            if "status_message" in kwargs:
                message = kwargs["status_message"]
                attrs["status_message"] = message if isinstance(message, str) and message in _ERROR_CLASSES else None
            if "model" in kwargs:
                model = accept_model(kwargs.get("model"))
                if model:
                    attrs["model"] = model
            if "usage_details" in kwargs:
                usage = _exact_usage(kwargs.get("usage_details"))
                if usage:
                    attrs["usage_details"] = usage
            self._update(**attrs)
        except Exception:
            return


class _SafeClient:
    """The only SDK surface this module uses."""

    __slots__ = ("_start", "_flush")

    def __init__(self, client: Any) -> None:
        self._start = client.start_as_current_observation
        self._flush = getattr(client, "flush", None)

    @contextmanager
    def start_as_current_observation(self, *, name: str, as_type: str = "span", **kwargs: Any) -> Iterator[_SafeObservation]:
        kind = as_type if as_type in {"span", "generation"} else "span"
        attrs: dict[str, Any] = {
            "name": name if isinstance(name, str) and name in _OPERATIONS else "unknown",
            "as_type": kind,
            "input": _populated(kwargs.get("input")),
            "output": _populated(kwargs.get("output")),
        }
        if "metadata" in kwargs:
            attrs["metadata"] = mask(data=dict(kwargs.get("metadata") or {}))
        if kind == "generation":
            model = accept_model(kwargs.get("model"))
            if model:
                attrs["model"] = model
            usage = _exact_usage(kwargs.get("usage_details"))
            if usage:
                attrs["usage_details"] = usage
        cm = self._start(**attrs)
        try:
            observation = cm.__enter__()
        except Exception:
            try:
                cm.__exit__(None, None, None)
            except Exception:
                pass
            raise
        try:
            yield _SafeObservation(observation)
        finally:
            try:
                cm.__exit__(None, None, None)
            except Exception:
                pass

    def flush(self) -> None:
        flush = self._flush
        if flush is None:
            return
        try:
            flush()
        except Exception:
            return


class _Span:
    __slots__ = (
        "operation", "model", "started", "finished", "observation", "extra", "record",
        "prompt_total", "completion_total", "input_override", "output_override",
    )

    def __init__(self, operation: str, model: str | None, started: float) -> None:
        self.operation = operation
        self.model = accept_model(model)
        self.started = started
        self.finished = False
        self.observation: _SafeObservation | None = None
        self.extra: dict[str, Any] = {}
        self.record: dict[str, Any] = {}
        self.prompt_total: int | None = None
        self.completion_total: int | None = None
        self.input_override: dict[str, Any] | None = None
        self.output_override: dict[str, Any] | None = None

    def note_model(self, model: Any) -> None:
        try:
            accepted = accept_model(model)
            if accepted:
                self.model = accepted
        except Exception:
            return

    def observe(
        self,
        *,
        chunk_count: Any = None,
        prompt_tokens: Any = None,
        completion_tokens: Any = None,
        score: Any = None,
        input: Any = None,
        output: Any = None,
    ) -> None:
        try:
            if chunk_count is not None:
                self.extra["chunk_count"] = chunk_count
            if type(prompt_tokens) is int and prompt_tokens >= 0:
                self.prompt_total = (self.prompt_total or 0) + prompt_tokens
                self.extra["prompt_tokens"] = self.prompt_total
            if type(completion_tokens) is int and completion_tokens >= 0:
                self.completion_total = (self.completion_total or 0) + completion_tokens
                self.extra["completion_tokens"] = self.completion_total
            if score is not None:
                self.extra["score"] = score
            if isinstance(input, dict):
                self.input_override = mask(data=input)
            if isinstance(output, dict):
                self.output_override = mask(data=output)
        except Exception:
            return

    def finish_ok(self) -> None:
        self._finish("ok", None)

    def finish_error(self, error_class: str) -> None:
        self._finish("error", error_class)

    def _io(self, status: str, error_class: str | None, override: dict[str, Any] | None) -> dict[str, Any]:
        data: dict[str, Any] = {
            "operation": self.operation,
            "agent": AGENT_NAME,
            "project": PROJECT_NAME,
            "environment": environment_name(),
            "status": status,
        }
        if self.model:
            data["model"] = self.model
        if "chunk_count" in self.extra:
            data["chunk_count"] = self.extra["chunk_count"]
        if "score" in self.extra:
            data["score"] = self.extra["score"]
        if error_class:
            data["error_class"] = error_class
        if override:
            data.update(override)
        return _populated(data)

    def _usage(self) -> dict[str, int] | None:
        if self.operation not in _GENERATION_OPS:
            return None
        usage: dict[str, int] = {}
        if self.prompt_total is not None:
            usage["input"] = self.prompt_total
            usage["prompt_tokens"] = self.prompt_total
        if self.completion_total is not None:
            usage["output"] = self.completion_total
            usage["completion_tokens"] = self.completion_total
        return usage or None

    def _finish(self, status: str, error_class: str | None) -> None:
        try:
            if self.finished:
                return
            self.finished = True
            duration_ms = int((time.perf_counter() - self.started) * 1000)
            record: dict[str, Any] = {
                "operation": self.operation,
                "agent": AGENT_NAME,
                "status": status,
                "duration_ms": duration_ms,
                "environment": environment_name(),
                "project": PROJECT_NAME,
                **self.extra,
            }
            if self.model:
                record["model"] = self.model
            if error_class:
                record["error_class"] = error_class
            self.record = mask(data=record) or {}
            observation = self.observation
            if observation is None:
                return
            update: dict[str, Any] = {
                "input": self._io(status, error_class, self.input_override),
                "output": self._io(status, error_class, self.output_override),
                "metadata": self.record,
                "level": "ERROR" if status == "error" else "DEFAULT",
                "status_message": self.record.get("error_class") if status == "error" else None,
            }
            if self.operation in _GENERATION_OPS and self.model:
                update["model"] = self.model
            usage = self._usage()
            if usage:
                update["usage_details"] = usage
            observation.update(**update)
        except Exception:
            self.finished = True


def _export_span(span: Any) -> bool:
    """Export only our AI operations. Drop auto-instrumented HTTP or model spans."""
    try:
        name = getattr(span, "name", None)
        return isinstance(name, str) and name in _OPERATIONS
    except Exception:
        return False


def _load_sdk() -> Any:
    """Import Langfuse on first use. None when the package is not installed."""
    global _Langfuse
    if _Langfuse is not None:
        return _Langfuse
    try:
        from langfuse import Langfuse as sdk
    except ImportError:
        return None
    _Langfuse = sdk
    return _Langfuse


def get_client() -> Any | None:
    """Lazy SDK client. None when tracing is off or cannot start."""
    global _client, _client_attempted
    with _client_lock:
        if _client_attempted:
            return _client
        _client_attempted = True
        try:
            public_key = os.environ.get(PUBLIC_KEY_ENV) or ""
            secret_key = os.environ.get(SECRET_KEY_ENV) or ""
            if not public_key or not secret_key:
                _client = None
                return None
            sdk = _load_sdk()
            if sdk is None:
                _client = None
                return None
            host = os.environ.get(HOST_ENV) or default_host()
            # Same lazy import as the SDK: ordinary requests must not load OpenTelemetry.
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider

            provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}))
            sdk_kwargs: dict[str, Any] = {
                "public_key": public_key,
                "secret_key": secret_key,
                "base_url": host,
                "host": host,
                "timeout": 2,
                "tracing_enabled": True,
                "flush_interval": 1.0,
                "environment": environment_name(),
                "mask": mask,
                "should_export_span": _export_span,
                "tracer_provider": provider,
            }
            if _span_exporter_for_tests is not None:
                sdk_kwargs["span_exporter"] = _span_exporter_for_tests
            raw = sdk(**sdk_kwargs)
            _client = _SafeClient(raw)
        except Exception:
            _client = None
        return _client


def flush(*, wait: float = 0.0) -> None:
    """Flush off the request thread so a down host cannot stall an AI call."""
    client = _client
    if client is None:
        return

    def _run() -> None:
        try:
            client.flush()
        except Exception:
            return

    thread = threading.Thread(target=_run, name="nmr-langfuse-flush", daemon=True)
    thread.start()
    if wait > 0:
        thread.join(timeout=wait)


@contextmanager
def batch_span(
    operation: str,
    *,
    count: int | None = None,
    model: str | None = None,
) -> Iterator[_Span | _NullSpan | _ForwardSpan]:
    """One span for a whole batch. The count, when set, is a chunk band."""
    with ai_span(operation, model=model) as span:
        if count is not None:
            span.observe(chunk_count=count)
        yield span


@contextmanager
def ai_span(operation: str, *, model: str | None = None) -> Iterator[_Span | _NullSpan | _ForwardSpan]:
    """One AI call. Telemetry failures never change the call's result.

    A nested span of an operation that is already open does not start another
    root trace. It forwards token usage onto the open generation. Batch callers
    open the outer span; per-item work stays inside it.
    """
    if _trace_blocked(operation):
        yield _NullSpan()
        return
    open_ops = _open_ops.get()
    if operation in open_ops:
        outer = _active_span.get()
        if outer is not None and outer.operation == operation:
            yield _ForwardSpan(outer)
            return
        yield _NullSpan()
        return
    op_token = _open_ops.set(open_ops | {operation})
    try:
        yield from _ai_span_open(operation, model)
    finally:
        _open_ops.reset(op_token)


def _ai_span_open(operation: str, model: str | None) -> Iterator[_Span | _NullSpan]:
    state = _Span(operation, model, time.perf_counter())
    kind = "generation" if operation in _GENERATION_OPS else "span"
    seeded = {
        "operation": operation,
        "agent": AGENT_NAME,
        "model": state.model,
        "project": PROJECT_NAME,
        "environment": environment_name(),
    }
    cm: Any = None
    attr_cm: Any = None
    active = _active_span.set(state)
    try:
        try:
            client = get_client()
            if client is not None:
                cm = client.start_as_current_observation(
                    name=operation,
                    as_type=kind,
                    model=state.model,
                    input=seeded,
                    output={**seeded, "status": "ok"},
                    metadata={
                        "operation": operation,
                        "agent": AGENT_NAME,
                        "model": state.model,
                        "project": PROJECT_NAME,
                        "environment": environment_name(),
                    },
                )
                state.observation = cm.__enter__()
                try:
                    from langfuse import propagate_attributes

                    attr_cm = propagate_attributes(
                        user_id=AGENT_NAME,
                        metadata={"agent": AGENT_NAME},
                        trace_name=operation,
                    )
                    attr_cm.__enter__()
                except Exception:
                    attr_cm = None
        except Exception:
            if cm is not None:
                try:
                    cm.__exit__(None, None, None)
                except Exception:
                    pass
            cm = None
            state.observation = None
        try:
            yield state
        except Exception as exc:
            try:
                state.finish_error(type(exc).__name__)
            except Exception:
                pass
            raise
        else:
            try:
                if not state.finished:
                    state.finish_ok()
            except Exception:
                pass
    finally:
        _active_span.reset(active)
        if attr_cm is not None:
            try:
                attr_cm.__exit__(None, None, None)
            except Exception:
                pass
        if cm is not None:
            try:
                cm.__exit__(None, None, None)
            except Exception:
                pass
        try:
            flush(wait=0)
        except Exception:
            pass
