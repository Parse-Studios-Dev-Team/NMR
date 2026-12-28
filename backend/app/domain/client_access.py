"""T14: owner-approved account links, link audit, and client offboarding.

Linking rule (modelled on QuickBooks/Xero: the client invites the
accountant, never the other way round):

* An admin who is already linked to an account may link or unlink other
  users on it directly. That is the household/owner case.
* An admin who is not linked to an account cannot link anyone to it,
  themselves included. The change becomes a pending grant that a linked
  owner (owner, admin, or super_admin on that account, signed in as a
  person, not the requester or grantee) approves or denies. Grants expire
  after 30 days.
* An account with no linked person yet (just created, no client) links
  directly; that bootstrap link is still logged.

Every link, unlink, grant request, decision, and offboarding step writes to
the append-only ``audit_log`` with ids and counts only, never payees or
amounts.

Offboarding is two steps (Mercury/Xero revoke first; Plaid ``/item/remove``
on exit):

1. revoke: drop every user link (automation too), revoke agent credentials
   of users left with no account, cancel pending grants, mark the account
   inactive and ``offboarded_at``.
2. delete: after revoke, after the grace window (default 30 days), and only
   with a written request from the client on file, remove every row
   for the account. Backups made before this keep a copy until they age out
   (BACKUP_RETENTION_NOTE). ``audit_log`` is append-only and is kept.

Protected accounts and accounts holding protected entries (Louis's rows;
``NMR_RETRO_PROTECTED_*``) are refused at both steps.
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from app.domain.debts import grant_funding_account_debts
from app.domain.retro_reconcile import protected_account_ids, protected_entry_ids

APPROVER_ROLES = frozenset({"owner", "admin", "super_admin"})
GRANT_TTL_DAYS = 30
BACKUP_RETENTION_NOTE = (
    "Deleted from the live database now. Backups taken before today still hold a copy "
    "until they age out (up to 12 weeks under the current backup schedule). "
    "The audit log keeps ids and counts for this offboarding and is not deleted."
)
GRACE_ENV = "NMR_OFFBOARD_DELETE_GRACE_DAYS"
DEFAULT_GRACE_DAYS = 30
WRITTEN_REQUEST_KINDS = frozenset({"email", "letter", "signed_form", "portal_message"})


def _audit(
    db: Connection,
    actor_id: int | None,
    action: str,
    entity: str,
    entity_id: int,
    payload: dict[str, Any],
) -> None:
    db.execute(
        text(
            """
            INSERT INTO audit_log (user_id, action, entity, entity_id, payload)
            VALUES (:user_id, :action, :entity, :entity_id, CAST(:payload AS jsonb))
            """
        ),
        {
            "user_id": actor_id,
            "action": action,
            "entity": entity,
            "entity_id": entity_id,
            "payload": json.dumps(payload, default=str),
        },
    )


def _linked_ids(db: Connection, user_id: int) -> set[int]:
    rows = db.execute(
        text("SELECT account_id FROM user_accounts WHERE user_id = :u"), {"u": user_id}
    ).fetchall()
    return {row[0] for row in rows}


def linked_people(db: Connection, account_id: int) -> list[dict[str, Any]]:
    """Active, non-automation users linked to the account."""
    rows = db.execute(
        text(
            """
            SELECT u.id, u.username, u.role
            FROM user_accounts ua JOIN users u ON u.id = ua.user_id
            WHERE ua.account_id = :a AND u.is_automation = false AND u.is_active = true
            ORDER BY u.id
            """
        ),
        {"a": account_id},
    ).mappings().all()
    return [dict(row) for row in rows]


def _account(db: Connection, account_id: int, *, lock: bool = False) -> Any:
    row = db.execute(
        text(
            "SELECT id, name, type, active, offboarded_at FROM accounts WHERE id = :a"
            + (" FOR UPDATE" if lock else "")
        ),
        {"a": account_id},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
    return row


def needs_owner_approval(db: Connection, actor_id: int, grantee_id: int, account_id: int) -> bool:
    if account_id in _linked_ids(db, actor_id):
        return False
    others = [p for p in linked_people(db, account_id) if p["id"] != grantee_id]
    return bool(others)


def _request_grant(
    db: Connection, actor_id: int, grantee_id: int, account_id: int, reason: str | None
) -> int:
    existing = db.execute(
        text(
            """
            SELECT id FROM account_access_grants
            WHERE account_id = :a AND grantee_user_id = :g AND status = 'pending'
            """
        ),
        {"a": account_id, "g": grantee_id},
    ).scalar_one_or_none()
    if existing is not None:
        return int(existing)
    grant_id = db.execute(
        text(
            """
            INSERT INTO account_access_grants
                (account_id, grantee_user_id, requested_by, reason, expires_at)
            VALUES (:a, :g, :r, :reason, :exp)
            RETURNING id
            """
        ),
        {
            "a": account_id,
            "g": grantee_id,
            "r": actor_id,
            "reason": reason,
            "exp": datetime.now(UTC) + timedelta(days=GRANT_TTL_DAYS),
        },
    ).scalar_one()
    _audit(
        db,
        actor_id,
        "access_grant_requested",
        "account",
        account_id,
        {"grant_id": grant_id, "grantee_user_id": grantee_id, "self_link": actor_id == grantee_id},
    )
    return int(grant_id)


def _link(db: Connection, actor_id: int | None, user_id: int, account_id: int, how: str) -> None:
    db.execute(
        text(
            """
            INSERT INTO user_accounts (user_id, account_id) VALUES (:u, :a)
            ON CONFLICT (user_id, account_id) DO NOTHING
            """
        ),
        {"u": user_id, "a": account_id},
    )
    grant_funding_account_debts(db, user_id, [account_id])
    _audit(db, actor_id, "account_link", "account", account_id, {"user_id": user_id, "via": how})


def apply_account_links(
    db: Connection,
    actor: dict[str, Any],
    user_id: int,
    account_ids: list[int],
    *,
    reason: str | None = None,
) -> list[dict[str, int]]:
    """Set a user's account links. Returns grants left pending owner approval."""
    target = set(account_ids)
    current = _linked_ids(db, user_id)
    for account_id in sorted(current - target):
        db.execute(
            text("DELETE FROM user_accounts WHERE user_id = :u AND account_id = :a"),
            {"u": user_id, "a": account_id},
        )
        _audit(db, actor["id"], "account_unlink", "account", account_id, {"user_id": user_id})
    pending: list[dict[str, int]] = []
    for account_id in sorted(target - current):
        if needs_owner_approval(db, actor["id"], user_id, account_id):
            grant_id = _request_grant(db, actor["id"], user_id, account_id, reason)
            pending.append({"grant_id": grant_id, "account_id": account_id})
            continue
        how = "member" if account_id in _linked_ids(db, actor["id"]) else "bootstrap"
        _link(db, actor["id"], user_id, account_id, how)
    return pending


def pending_grants_for_user(db: Connection, user_id: int) -> list[dict[str, int]]:
    rows = db.execute(
        text(
            """
            SELECT id AS grant_id, account_id FROM account_access_grants
            WHERE grantee_user_id = :u AND status = 'pending' AND expires_at > now()
            ORDER BY id
            """
        ),
        {"u": user_id},
    ).mappings().all()
    return [dict(row) for row in rows]


def _expire_stale(db: Connection) -> None:
    db.execute(
        text(
            """
            UPDATE account_access_grants SET status = 'expired'
            WHERE status = 'pending' AND expires_at <= now()
            """
        )
    )


def _can_decide(db: Connection, user: dict[str, Any], grant: Any) -> bool:
    if user["id"] in (grant["grantee_user_id"], grant["requested_by"]):
        return False
    if user.get("is_automation") or user["role"] not in APPROVER_ROLES:
        return False
    return grant["account_id"] in _linked_ids(db, user["id"])


_GRANT_SELECT = """
    SELECT g.id, g.account_id, a.name AS account_name, g.grantee_user_id,
           gu.username AS grantee_username, g.requested_by, ru.username AS requested_by_username,
           g.status, g.reason, g.expires_at, g.created_at, g.decided_by, g.decided_at
    FROM account_access_grants g
    JOIN accounts a ON a.id = g.account_id
    JOIN users gu ON gu.id = g.grantee_user_id
    LEFT JOIN users ru ON ru.id = g.requested_by
"""


def _serialize_grant(row: Any, can_decide: bool) -> dict[str, Any]:
    out = {key: row[key] for key in row.keys()}
    for key in ("expires_at", "created_at", "decided_at"):
        if out.get(key) is not None:
            out[key] = out[key].isoformat()
    out["can_decide"] = can_decide
    return out


def list_grants(db: Connection, user: dict[str, Any]) -> list[dict[str, Any]]:
    _expire_stale(db)
    rows = db.execute(
        text(
            _GRANT_SELECT
            + """
            WHERE g.requested_by = :u OR g.grantee_user_id = :u
               OR g.account_id IN (SELECT account_id FROM user_accounts WHERE user_id = :u)
            ORDER BY g.id
            """
        ),
        {"u": user["id"]},
    ).mappings().all()
    return [_serialize_grant(row, row["status"] == "pending" and _can_decide(db, user, row)) for row in rows]


def decide_grant(db: Connection, user: dict[str, Any], grant_id: int, approve: bool) -> dict[str, Any]:
    _expire_stale(db)
    row = db.execute(
        text(_GRANT_SELECT + " WHERE g.id = :id FOR UPDATE OF g"), {"id": grant_id}
    ).mappings().fetchone()
    visible = row is not None and (
        user["id"] in (row["grantee_user_id"], row["requested_by"])
        or row["account_id"] in _linked_ids(db, user["id"])
    )
    if not visible:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grant not found")
    if not _can_decide(db, user, row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an owner already on this account can decide, and not for their own request",
        )
    if row["status"] != "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Grant is {row['status']}")
    new_status = "approved" if approve else "denied"
    db.execute(
        text(
            """
            UPDATE account_access_grants
            SET status = :s, decided_by = :u, decided_at = now()
            WHERE id = :id
            """
        ),
        {"s": new_status, "u": user["id"], "id": grant_id},
    )
    _audit(
        db,
        user["id"],
        f"access_grant_{new_status}",
        "account",
        row["account_id"],
        {"grant_id": grant_id, "grantee_user_id": row["grantee_user_id"], "decider_user_id": user["id"]},
    )
    if approve:
        _link(db, user["id"], row["grantee_user_id"], row["account_id"], f"grant:{grant_id}")
    updated = db.execute(text(_GRANT_SELECT + " WHERE g.id = :id"), {"id": grant_id}).mappings().one()
    return _serialize_grant(updated, False)


# --- Offboarding -----------------------------------------------------------


def _account_tables(db: Connection) -> list[str]:
    rows = db.execute(
        text(
            """
            SELECT c.table_name
            FROM information_schema.columns c
            JOIN information_schema.tables t
              ON t.table_name = c.table_name AND t.table_schema = c.table_schema
            WHERE c.table_schema = current_schema()
              AND c.column_name = 'account_id'
              AND t.table_type = 'BASE TABLE'
              AND c.table_name NOT IN ('audit_log', 'account_access_grants')
            ORDER BY c.table_name
            """
        )
    ).fetchall()
    return [row[0] for row in rows]


def _row_counts(db: Connection, account_id: int) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in _account_tables(db):
        n = db.execute(
            text(f'SELECT COUNT(*) FROM "{table}" WHERE account_id = :a'), {"a": account_id}
        ).scalar_one()
        if n:
            counts[table] = int(n)
    counts["accounts"] = 1
    return counts


def _protected(db: Connection, account_id: int) -> bool:
    if account_id in protected_account_ids():
        return True
    ids = sorted(protected_entry_ids())
    if not ids:
        return False
    hit = db.execute(
        text("SELECT 1 FROM ledger_entries WHERE account_id = :a AND id IN :ids LIMIT 1").bindparams(
            bindparam("ids", expanding=True)
        ),
        {"a": account_id, "ids": ids},
    ).fetchone()
    return hit is not None


def _inbound_transfer_refs(db: Connection, account_id: int) -> dict[str, int]:
    row = db.execute(
        text(
            """
            SELECT
              COUNT(*) FILTER (WHERE a.offboarded_at IS NULL) AS live,
              COUNT(*) FILTER (WHERE a.offboarded_at IS NOT NULL) AS offboarded
            FROM scheduled s JOIN accounts a ON a.id = s.account_id
            WHERE s.transfer_account_id = :a AND s.account_id <> :a
            """
        ),
        {"a": account_id},
    ).mappings().one()
    return {"live": int(row["live"]), "offboarded": int(row["offboarded"])}


def _grace_days() -> int:
    try:
        return max(0, int(os.environ.get(GRACE_ENV, str(DEFAULT_GRACE_DAYS))))
    except ValueError:
        return DEFAULT_GRACE_DAYS


def check_written_request(request: dict[str, Any] | None) -> dict[str, Any]:
    """The client's written request to delete, as the operator records it (no message body).

    Needs who sent it, how (email, letter, signed form, portal message), the date it was
    received (not in the future), and a reference the operator can find it by again.
    """
    if not request:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Delete needs the client's written request: written_request {received_on, from_name, kind, reference}",
        )
    kind = (request.get("kind") or "").strip()
    from_name = (request.get("from_name") or "").strip()
    reference = (request.get("reference") or "").strip()
    received = request.get("received_on")
    if isinstance(received, str):
        try:
            received = date.fromisoformat(received)
        except ValueError:
            received = None
    problems = []
    if kind not in WRITTEN_REQUEST_KINDS:
        problems.append("kind must be one of " + ", ".join(sorted(WRITTEN_REQUEST_KINDS)))
    if not from_name:
        problems.append("from_name is required")
    if len(reference) < 3:
        problems.append("reference is required (where the request is filed)")
    if not isinstance(received, date) or received > datetime.now(UTC).date():
        problems.append("received_on must be a date, not in the future")
    if problems:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="written_request: " + "; ".join(problems))
    return {"received_on": received.isoformat(), "from_name": from_name[:200], "kind": kind, "reference": reference[:200]}


def _credentials_to_revoke(db: Connection, account_id: int) -> list[int]:
    rows = db.execute(
        text(
            """
            SELECT DISTINCT c.user_id
            FROM user_agent_credentials c
            JOIN user_accounts ua ON ua.user_id = c.user_id AND ua.account_id = :a
            JOIN users u ON u.id = c.user_id AND u.is_automation = false
            WHERE c.revoked_at IS NULL
              AND NOT EXISTS (
                SELECT 1 FROM user_accounts o
                WHERE o.user_id = c.user_id AND o.account_id <> :a
              )
            ORDER BY c.user_id
            """
        ),
        {"a": account_id},
    ).fetchall()
    return [row[0] for row in rows]


def offboard_preview(db: Connection, actor: dict[str, Any], account_id: int) -> dict[str, Any]:
    acct = _account(db, account_id)
    protected = _protected(db, account_id)
    inbound = _inbound_transfer_refs(db, account_id)
    stage = "deletable" if acct["offboarded_at"] is not None else "active"
    blockers: list[str] = []
    if protected:
        blockers.append("protected account or protected rows")
    if inbound["live"]:
        blockers.append("another live account has a scheduled transfer into this account")
    preview = {
        "account_id": account_id,
        "account_name": acct["name"],
        "stage": stage,
        "offboarded_at": acct["offboarded_at"].isoformat() if acct["offboarded_at"] else None,
        "linked_people": linked_people(db, account_id),
        "agent_credentials_to_revoke": _credentials_to_revoke(db, account_id),
        "row_counts": _row_counts(db, account_id),
        "inbound_scheduled_transfers": inbound,
        "protected": protected,
        "blockers": blockers,
        "delete_grace_days": _grace_days(),
        "delete_opens_at": (
            (acct["offboarded_at"] + timedelta(days=_grace_days())).isoformat() if acct["offboarded_at"] else None
        ),
        "delete_needs_written_request": True,
        "backup_retention_note": BACKUP_RETENTION_NOTE,
        "steps": [
            "POST .../offboard/revoke with confirm_name: removes every link and agent access now.",
            "POST .../offboard/delete with confirm_name and written_request, after the grace window: removes the account rows.",
        ],
    }
    _audit(db, actor["id"], "client_offboard_preview", "account", account_id, {"stage": stage})
    return preview


def _check_confirm(acct: Any, confirm_name: str) -> None:
    if (confirm_name or "").strip() != acct["name"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="confirm_name must match the account name exactly",
        )


def offboard_revoke(db: Connection, actor: dict[str, Any], account_id: int, confirm_name: str) -> dict[str, Any]:
    acct = _account(db, account_id, lock=True)
    _check_confirm(acct, confirm_name)
    if _protected(db, account_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Account is protected")
    revoke_users = _credentials_to_revoke(db, account_id)
    if revoke_users:
        db.execute(
            text(
                """
                UPDATE user_agent_credentials SET revoked_at = now()
                WHERE revoked_at IS NULL AND user_id IN :ids
                """
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": revoke_users},
        )
    unlinked = db.execute(
        text("DELETE FROM user_accounts WHERE account_id = :a RETURNING user_id"), {"a": account_id}
    ).fetchall()
    cancelled = db.execute(
        text(
            """
            UPDATE account_access_grants SET status = 'cancelled', decided_by = :u, decided_at = now()
            WHERE account_id = :a AND status = 'pending'
            RETURNING id
            """
        ),
        {"a": account_id, "u": actor["id"]},
    ).fetchall()
    db.execute(
        text(
            """
            UPDATE accounts SET active = false, offboarded_at = COALESCE(offboarded_at, now())
            WHERE id = :a
            """
        ),
        {"a": account_id},
    )
    result = {
        "account_id": account_id,
        "unlinked_user_ids": sorted(row[0] for row in unlinked),
        "agent_credentials_revoked_for": revoke_users,
        "grants_cancelled": len(cancelled),
        "stage": "deletable",
    }
    _audit(
        db,
        actor["id"],
        "client_offboard_revoke",
        "account",
        account_id,
        {k: v for k, v in result.items() if k != "stage"},
    )
    return result


def offboard_delete(
    db: Connection,
    actor: dict[str, Any],
    account_id: int,
    confirm_name: str,
    written_request: dict[str, Any] | None = None,
) -> dict[str, Any]:
    acct = _account(db, account_id, lock=True)
    _check_confirm(acct, confirm_name)
    if acct["offboarded_at"] is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Revoke access first (offboard/revoke), then delete",
        )
    grace = _grace_days()
    if grace and acct["offboarded_at"] > datetime.now(UTC) - timedelta(days=grace):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Delete opens {grace} days after access was revoked",
        )
    request = check_written_request(written_request)
    if _protected(db, account_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Account is protected")
    inbound = _inbound_transfer_refs(db, account_id)
    if inbound["live"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another live account has a scheduled transfer into this account",
        )
    counts = _row_counts(db, account_id)
    params = {"a": account_id}
    # Rows outside this account that point at it: clear the pointer only.
    db.execute(
        text(
            """
            UPDATE statement_lines SET matched_entry_id = NULL
            WHERE matched_entry_id IN (SELECT id FROM ledger_entries WHERE account_id = :a)
            """
        ),
        params,
    )
    db.execute(
        text("UPDATE scheduled SET transfer_account_id = NULL WHERE transfer_account_id = :a AND account_id <> :a"),
        params,
    )
    db.execute(text("DELETE FROM ledger_entries WHERE account_id = :a"), params)
    db.execute(text("DELETE FROM scheduled WHERE account_id = :a"), params)
    db.execute(text("DELETE FROM budget_months WHERE account_id = :a"), params)
    db.execute(text("DELETE FROM account_access_grants WHERE account_id = :a"), params)
    for table in _account_tables(db):
        db.execute(text(f'DELETE FROM "{table}" WHERE account_id = :a'), params)
    db.execute(text("DELETE FROM accounts WHERE id = :a"), params)
    left = {t: n for t, n in _row_counts(db, account_id).items() if t != "accounts"}
    if left:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Offboarding left rows behind; nothing was deleted",
        )
    _audit(
        db,
        actor["id"],
        "client_offboard_delete",
        "account",
        account_id,
        {"row_counts": counts, "written_request": request},
    )
    return {
        "account_id": account_id,
        "deleted": True,
        "written_request": request,
        "row_counts": counts,
        "backup_retention_note": BACKUP_RETENTION_NOTE,
    }
