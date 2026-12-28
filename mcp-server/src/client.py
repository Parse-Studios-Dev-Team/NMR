"""Thin HTTP client. Does not compute balances."""

from __future__ import annotations

import base64
import json
from datetime import date
from typing import Any

import httpx

import tracing


# Sentences we own, or that clients already branch on, get a name that stays
# put when the wording of ``detail`` changes. Anything else uses the status.
_DETAIL_CODES = {
    "Max 100 entries per call": "MAX_ENTRIES",
    "Split amounts must be positive": "SPLIT_AMOUNTS_MUST_BE_POSITIVE",
    "Access denied": "ACCESS_DENIED",
    "Insufficient permissions": "INSUFFICIENT_PERMISSIONS",
}
_STATUS_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    501: "NOT_IMPLEMENTED",
    503: "UNAVAILABLE",
}


def _token_is_agent(token: str) -> bool:
    """Read the unsigned agt claim. The backend still verifies the signature."""
    parts = token.split(".")
    if len(parts) != 3:
        return False
    padded = parts[1] + ("=" * (-len(parts[1]) % 4))
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, json.JSONDecodeError):
        return False
    return bool(isinstance(payload, dict) and payload.get("agt"))


def _mcp_read_route(method: str, route: str, token: str) -> str:
    """Agent reads of unmasked human ledger HTTP go through the MCP prefix."""
    if method.upper() != "GET" or not _token_is_agent(token):
        return route
    if route == "/api/ledger" or route.startswith("/api/ledger/") or route == "/api/accounts" or route.startswith(
        "/api/accounts/"
    ):
        return "/api/mcp" + route[4:]
    return route


def error_code(status: int, detail: Any) -> str:
    """Stable token for a tool error. Not derived by rewriting the sentence."""
    if isinstance(detail, str):
        named = _DETAIL_CODES.get(detail)
        if named:
            return named
    try:
        status_int = int(status)
    except (TypeError, ValueError):
        return "REQUEST_FAILED"
    return _STATUS_CODES.get(status_int, "REQUEST_FAILED")


def tool_error(status: int, code: str, detail: Any) -> dict[str, Any]:
    """The only MCP tool-error shape: {status, code, detail}."""
    return {"status": int(status), "code": code, "detail": detail}


def api_error_payload(response: Any) -> dict[str, Any]:
    """Backend failure as {status, code, detail}, from a JSON or plain-text body."""
    status_code = int(response.status_code)
    detail = _error_detail(response)
    return tool_error(status_code, error_code(status_code, detail), detail)


def access_denied(response: Any) -> dict[str, Any]:
    """403 and 404 on a row the caller cannot see. Same code, real HTTP status."""
    return tool_error(int(response.status_code), "ACCESS_DENIED", "Access denied")


def raise_for_api_status(response: Any) -> None:
    """Raise HTTPStatusError whose message is {status, code, detail} from the body."""
    status_code = getattr(response, "status_code", None)
    if status_code is None or 200 <= int(status_code) < 300:
        return
    request = getattr(response, "request", None)
    if request is None:
        request = httpx.Request("GET", "http://nmr.invalid/")
    raise httpx.HTTPStatusError(
        json.dumps(api_error_payload(response)),
        request=request,
        response=response,
    )


def _error_detail(response: Any) -> Any:
    raw = response.text if isinstance(getattr(response, "text", None), str) else ""
    headers = getattr(response, "headers", None)
    content_type = ""
    if headers is not None and hasattr(headers, "get"):
        content_type = str(headers.get("content-type") or "")
    if "json" not in content_type.lower():
        return raw
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        return raw
    if isinstance(body, dict) and "detail" in body:
        detail = body["detail"]
        if isinstance(detail, (str, dict)):
            return detail
        return json.dumps(detail)
    if isinstance(body, str):
        return body
    return raw


def _error_payload(response: Any) -> dict[str, Any]:
    """Surface the backend's status and detail instead of a bare HTTP reason."""
    detail: Any = None
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        detail = body.get("detail")
    if isinstance(detail, list):
        parts: list[str] = []
        for item in detail:
            if isinstance(item, dict) and item.get("msg"):
                parts.append(str(item["msg"]))
            else:
                parts.append(str(item))
        detail = "; ".join(parts)
    elif isinstance(detail, dict):
        message = detail.get("message")
        detail = str(message) if message else str(detail)
    if not isinstance(detail, str) or not detail:
        detail = getattr(response, "reason_phrase", None) or "request failed"
    status_code = int(response.status_code)
    return tool_error(status_code, error_code(status_code, detail), detail)


def trace_response(span: Any, response: Any, *, method: str, route: str) -> None:
    """Telemetry only: stable codes, never detail, headers, request or response body."""
    try:
        status = int(response.status_code)
        if 200 <= status < 300:
            span.metadata.update(http_status=status)
            span.finish_ok()
            return
        code = None
        try:
            body = response.json()
            if isinstance(body, dict):
                code = body.get("code")
        except Exception:
            pass
        traced = route
        if traced.startswith("/api/mcp/"):
            traced = "/api" + traced[len("/api/mcp") :]
        template = tracing.route_template(traced)
        if code is None and method == "GET" and status in {403, 404} and template in {
            "/api/ledger", "/api/ledger/{entry_id}", "/api/accounts/balances",
            "/api/accounts/{account_id}/transactions", "/api/accounts/{account_id}/month-summary",
            "/api/accounts/{account_id}/owner-questions",
        }:
            code = "ACCESS_DENIED"
        if code is None and template == "/api/budget-months/close" and status == 409:
            code = "MONTH_CLOSE_REFUSED"
        if code is None:
            try:
                code = api_error_payload(response)["code"]
            except Exception:
                code = error_code(status, None)
        if not isinstance(code, str):
            code = "REQUEST_FAILED"
        span.finish_error("HTTPStatusError", error_code=code, http_status=status)
    except Exception:
        # Export/sanitization failures cannot change HTTP behavior.
        pass


class NmrHttpClient:
    def __init__(self, http: Any, token: str, *, credential_id: str | None = None) -> None:
        self._http = http
        self.token = token
        self.credential_id = credential_id
        self._headers = {"Authorization": f"Bearer {token}"}

    def _request(self, method: str, route: str, **kwargs: Any) -> Any:
        route = _mcp_read_route(method, route, self.token)
        with tracing.backend_span(tracing.backend_name(route, method), route=route, method=method) as span:
            response = getattr(self._http, method.lower())(route, **kwargs)
            trace_response(span, response, method=method, route=route)
            return response

    def list_accounts(self) -> list[dict[str, Any]]:
        response = self._request("GET", "/api/accounts", headers=self._headers)
        raise_for_api_status(response)
        return list(response.json()["accounts"])

    def get_morning_snapshot(self, account_id: int) -> dict[str, Any]:
        route = _mcp_read_route(
            "GET",
            f"/api/accounts/{account_id}/morning-snapshot",
            self.token,
        )
        response = self._http.get(
            route,
            headers=self._headers,
        )
        if response.status_code in {403, 404}:
            return access_denied(response)
        raise_for_api_status(response)
        return dict(response.json())

    def get_balance(self, account_id: int, as_of: date | None = None) -> dict[str, Any]:
        params = {"as_of": as_of.isoformat()} if as_of else {}
        response = self._request(
            "GET",
            f"/api/accounts/{account_id}/balance",
            headers=self._headers,
            params=params,
        )
        raise_for_api_status(response)
        return dict(response.json())

    def me(self) -> dict[str, Any]:
        response = self._request("GET", "/api/auth/me", headers=self._headers)
        raise_for_api_status(response)
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError("identity body must be an object")
        return body

    def add_transactions(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/ledger/batch", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def get_transaction(self, entry_id: int) -> dict[str, Any]:
        response = self._request("GET", f"/api/ledger/{entry_id}", headers=self._headers)
        if response.status_code in {403, 404}:
            return access_denied(response)
        raise_for_api_status(response)
        body = dict(response.json())
        body["ref"] = f"[ID: {body['id']}]"
        return body

    def apply_projection(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = dict(payload)
        # Always ask the API. A hidden account must 403 before confirm.
        # The server refuses a write that has no preview token.
        response = self._request("POST", "/api/projection/apply", headers=self._headers, json=body)
        if (
            body.get("dry_run") is False
            and not body.get("preview_token")
            and response.status_code in {400, 422}
        ):
            return tool_error(
                400,
                "CONFIRM_REQUIRED",
                "Preview this apply and pass its preview token before writing.",
            )
        raise_for_api_status(response)
        return dict(response.json())

    def forecast_what_if(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/projection/what-if", headers=self._headers, json=payload)
        if response.status_code == 403:
            try:
                body = response.json()
            except (json.JSONDecodeError, ValueError):
                body = None
            if (
                isinstance(body, dict)
                and body.get("status") == 403
                and body.get("code") == "ACCESS_DENIED"
                and body.get("detail") == "Use the NMR app to run what-if scenarios."
            ):
                return {
                    "status": 403,
                    "code": "ACCESS_DENIED",
                    "detail": "Use the NMR app to run what-if scenarios.",
                }
            return access_denied(response)
        raise_for_api_status(response)
        return dict(response.json())

    def get_runway(self, params: dict[str, Any]) -> dict[str, Any]:
        response = self._request("GET", "/api/runway", headers=self._headers, params=params)
        if response.status_code in {403, 404}:
            return access_denied(response)
        raise_for_api_status(response)
        return dict(response.json())

    def read_transactions(self, params: dict[str, Any]) -> dict[str, Any]:
        account_id = params.get("account_id")
        query = {
            key: params[key]
            for key in ("from", "to", "uncategorized", "limit", "offset")
            if params.get(key) is not None
        }
        response = self._request(
            "GET",
            f"/api/accounts/{account_id}/transactions",
            headers=self._headers,
            params=query,
        )
        if response.status_code in {403, 404}:
            return access_denied(response)
        raise_for_api_status(response)
        return dict(response.json())

    def read_month_summary(self, account_id: int, month: str) -> dict[str, Any]:
        response = self._request(
            "GET",
            f"/api/accounts/{account_id}/month-summary",
            headers=self._headers,
            params={"month": month},
        )
        if response.status_code in {403, 404}:
            return access_denied(response)
        raise_for_api_status(response)
        return dict(response.json())

    def read_balances(self, params: dict[str, Any]) -> dict[str, Any]:
        query = {
            key: params[key]
            for key in ("as_of", "account_id")
            if params.get(key) is not None
        }
        response = self._request(
            "GET",
            "/api/accounts/balances",
            headers=self._headers,
            params=query,
        )
        if response.status_code in {403, 404}:
            return access_denied(response)
        raise_for_api_status(response)
        return dict(response.json())

    def list_transactions(self, params: dict[str, Any]) -> dict[str, Any]:
        query = {
            key: params[key]
            for key in ("account_id", "date_from", "date_to", "status", "payee", "category", "limit")
            if params.get(key) is not None
        }
        response = self._request("GET", "/api/ledger", headers=self._headers, params=query)
        if response.status_code in {403, 404}:
            return access_denied(response)
        raise_for_api_status(response)
        body = dict(response.json())
        for entry in body.get("entries") or []:
            entry["ref"] = f"[ID: {entry['id']}]"
        if "note" not in body:
            body["note"] = f"Results capped at {body.get('limit', 50)}"
        return body

    def clear_posted(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._http.post(
            "/api/ledger/clear-posted",
            headers=self._headers,
            json=payload,
        )
        if response.status_code in {403, 404}:
            return access_denied(response)
        raise_for_api_status(response)
        return dict(response.json())

    def update_transaction(self, entry_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("PATCH", f"/api/ledger/{entry_id}", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def delete_transaction(self, entry_id: int) -> dict[str, Any]:
        response = self._request(
            "DELETE",
            f"/api/ledger/{entry_id}",
            headers=self._headers,
            params={"confirm": "true"},
        )
        raise_for_api_status(response)
        return dict(response.json())

    def remove_import_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request(
            "POST",
            "/api/ledger/import-batch/remove",
            headers=self._headers,
            json=payload,
        )
        raise_for_api_status(response)
        return dict(response.json())

    def dismiss_duplicate_pair(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/ledger/dismiss-pair", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def get_projection(self, account_id: int, to: date | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"account_id": account_id}
        if to is not None:
            params["to"] = to.isoformat()
        response = self._request("GET", "/api/projection", headers=self._headers, params=params)
        raise_for_api_status(response)
        return dict(response.json())

    def get_envelopes(self, account_id: int, month: str) -> dict[str, Any]:
        response = self._request(
            "GET",
            "/api/envelopes",
            headers=self._headers,
            params={"account_id": account_id, "month": month},
        )
        raise_for_api_status(response)
        return dict(response.json())

    def rebalance_budget_guard(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = {key: payload[key] for key in ("account_id", "month") if payload.get(key) is not None}
        response = self._http.post("/api/budget-guard/rebalance", headers=self._headers, json=body)
        if response.status_code in {403, 404}:
            return access_denied(response)
        raise_for_api_status(response)
        return dict(response.json())

    def apply_budget_guard(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._http.post(
            "/api/budget-guard/apply",
            headers=self._headers,
            json={"proposal_id": payload["proposal_id"]},
        )
        if response.status_code in {403, 404}:
            return access_denied(response)
        raise_for_api_status(response)
        return dict(response.json())

    def assign_envelope(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("PUT", "/api/envelopes", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def close_month(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/budget-months/close", headers=self._headers, json=payload)
        if response.status_code == 409:
            body = response.json()
            detail = body.get("detail") if isinstance(body, dict) else None
            text = detail if isinstance(detail, str) and detail else "cannot close this budget month"
            return tool_error(409, "MONTH_CLOSE_REFUSED", text)
        raise_for_api_status(response)
        return dict(response.json())

    def get_envelope_history(self, params: dict[str, Any]) -> dict[str, Any]:
        query = {
            key: params[key]
            for key in ("account_id", "month", "category")
            if params.get(key) is not None
        }
        response = self._request("GET", "/api/envelopes/history", headers=self._headers, params=query)
        raise_for_api_status(response)
        return dict(response.json())

    def list_scheduled(self, account_id: int | None = None) -> dict[str, Any]:
        params = {"account_id": account_id} if account_id is not None else {}
        response = self._request("GET", "/api/scheduled", headers=self._headers, params=params)
        raise_for_api_status(response)
        return dict(response.json())

    def create_scheduled(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/scheduled", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def update_scheduled(self, scheduled_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request(
            "PATCH",
            f"/api/scheduled/{scheduled_id}",
            headers=self._headers,
            json=payload,
        )
        raise_for_api_status(response)
        return dict(response.json())

    def match_scheduled_occurrence(
        self, entry_id: int, bank_entry_id: int, *, override: bool = False
    ) -> Any:
        body: dict[str, Any] = {"entry_id": entry_id, "bank_entry_id": bank_entry_id}
        if override:
            body["override"] = True
        return self._request(
            "POST",
            "/api/scheduled/occurrences/match",
            headers=self._headers,
            json=body,
        )

    def skip_scheduled_occurrence(self, entry_id: int) -> Any:
        return self._request(
            "POST",
            "/api/scheduled/occurrences/skip",
            headers=self._headers,
            json={"entry_id": entry_id},
        )

    def unmatch_scheduled_occurrence(self, entry_id: int) -> Any:
        return self._request(
            "POST",
            "/api/scheduled/occurrences/unmatch",
            headers=self._headers,
            json={"entry_id": entry_id},
        )

    def unskip_scheduled_occurrence(self, entry_id: int) -> Any:
        return self._request(
            "POST",
            "/api/scheduled/occurrences/unskip",
            headers=self._headers,
            json={"entry_id": entry_id},
        )

    def stop_scheduled_future(self, scheduled_id: int) -> dict[str, Any]:
        response = self._request(
            "DELETE",
            f"/api/scheduled/{scheduled_id}/future",
            headers=self._headers,
            params={"confirm": "true"},
        )
        raise_for_api_status(response)
        return dict(response.json())

    def list_categories(self) -> dict[str, Any]:
        response = self._request("GET", "/api/categories", headers=self._headers)
        raise_for_api_status(response)
        return dict(response.json())

    def merge_categories(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/categories/merge", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def list_category_rules(self, account_id: int | None = None) -> dict[str, Any]:
        params = None if account_id is None else {"account_id": account_id}
        response = self._request("GET", "/api/category-rules", headers=self._headers, params=params)
        raise_for_api_status(response)
        return dict(response.json())

    def create_category_rule(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/category-rules", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def explain_category(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/category-rules/explain", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def apply_rules(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/category-rules/apply", headers=self._headers, json=payload)
        if response.status_code >= 400:
            return _error_payload(response)
        return dict(response.json())

    def categorize_rows(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/ledger/categorize", headers=self._headers, json=payload)
        if response.status_code >= 400:
            return _error_payload(response)
        return dict(response.json())

    def suggest_category(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/rag/suggest", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def suggest_month_plan(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/rag/suggest-month", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def reconcile_statement(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._http.post(
            "/api/statements/reconcile",
            headers=self._headers,
            json=payload,
        )
        if response.status_code == 403:
            try:
                body = response.json()
            except Exception:
                body = None
            if (
                isinstance(body, dict)
                and body.get("status") == 403
                and body.get("code") == "ACCESS_DENIED"
                and body.get("detail") == "Use the NMR app to reconcile statements."
            ):
                return {
                    "status": 403,
                    "code": "ACCESS_DENIED",
                    "detail": "Use the NMR app to reconcile statements.",
                }
            return access_denied(response)
        if response.status_code == 404:
            return access_denied(response)
        raise_for_api_status(response)
        return dict(response.json())

    def record_statement(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/statements", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def export_month_package(self, account_id: int, month: str) -> dict[str, Any]:
        response = self._request(
            "POST",
            "/api/export/month-package",
            headers=self._headers,
            json={"account_id": account_id, "month": month},
        )
        response.raise_for_status()
        return dict(response.json())

    def send_package_to_accountant(self, account_id: int, month: str) -> dict[str, Any]:
        response = self._request(
            "POST",
            "/api/export/month-package/send",
            headers=self._headers,
            json={"account_id": account_id, "month": month},
        )
        response.raise_for_status()
        return dict(response.json())

    def answer_cpa_followup(self, account_id: int, question_type: str, period: str) -> dict[str, Any]:
        response = self._request(
            "GET",
            f"/api/accounts/{account_id}/cpa-followup",
            headers=self._headers,
            params={"question_type": question_type, "period": period},
        )
        response.raise_for_status()
        return dict(response.json())

    def owner_questions(self, account_id: int, month: str | None = None) -> dict[str, Any]:
        params = {"month": month} if month else None
        response = self._request(
            "GET",
            f"/api/accounts/{account_id}/owner-questions",
            headers=self._headers,
            params=params,
        )
        if response.status_code in {403, 404}:
            return access_denied(response)
        raise_for_api_status(response)
        return dict(response.json())

    def privacy_status(self) -> dict[str, Any]:
        response = self._request("GET", "/api/privacy/status", headers=self._headers)
        response.raise_for_status()
        return dict(response.json())

    def get_reconciliation(self, account_id: int, period_end: str) -> dict[str, Any]:
        response = self._request(
            "GET",
            "/api/reconciliation",
            headers=self._headers,
            params={"account_id": account_id, "period_end": period_end},
        )
        raise_for_api_status(response)
        return dict(response.json())

    def create_client_account(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/accounts/client", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())

    def import_bank_feed(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._request("POST", "/api/accounts/bank-feed", headers=self._headers, json=payload)
        raise_for_api_status(response)
        return dict(response.json())
