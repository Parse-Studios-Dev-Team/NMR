"""Account reads are user-scoped via user_accounts."""

import re
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth.deps import (
    get_current_user,
    refuse_ledger_delete,
    require_ledger_entry_write,
    require_ledger_write,
)
from app.database import get_db
from app.domain.activity_read import read_account_transactions, read_balances, read_month_summary
from app.domain.balance import business_today, projected, snapshot, snapshot_payload
from app.domain.bank_feed import import_bank_feed, parse_bank_feed
from app.domain.budget_math import first_ledger_month
from app.domain.client_accounts import create_client_account
from app.domain.money import optional_money
from app.domain.statements import OPENING_IMPORT_KEY, save_opening_balance
from app.domain.owner_questions import owner_questions
from app.domain.runway import next_payday_date
from app.models.accounts import AccountCreate, AccountPatch, BankFeedImport, ClientAccountCreate
from app.auth.personal_deployment import mark_personal_onboarding
from app.utils.account_access import (
    agent_hides_business,
    account_labels,
    apply_household_account_limit,
    grant_created_account,
    require_owned_account,
)

ALLOWED_TYPES = frozenset({"checking", "savings", "cash"})
_ACCOUNT_NAME = re.compile(r"^(?=.*[A-Za-z])[A-Za-z0-9][A-Za-z0-9 &'.,-]{1,78}$")
NAME_ERROR = "Use a real account name, at least two characters, with a letter."
OPENING_PAIR = "opening_balance and opening_as_of must be sent together"
_ACCOUNT_SELECT = f"""
    a.id, a.name, a.type, a.active, a.business,
    opening.ending_balance AS opening_balance,
    opening.period_end AS opening_as_of,
    (
        SELECT MIN(real_statement.period_end)
        FROM statements real_statement
        WHERE real_statement.account_id = a.id
          AND real_statement.import_key IS DISTINCT FROM '{OPENING_IMPORT_KEY}'
    ) AS first_statement_on
"""
_OPENING_JOIN = f"""
    LEFT JOIN statements opening
        ON opening.account_id = a.id AND opening.import_key = '{OPENING_IMPORT_KEY}'
"""


def _clean_account_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not _ACCOUNT_NAME.match(cleaned):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=NAME_ERROR)
    return cleaned


def _parse_opening(balance: object, as_of: date | None) -> tuple[Decimal | None, date | None]:
    try:
        amount = optional_money(balance)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if (amount is None) != (as_of is None):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=OPENING_PAIR)
    return amount, as_of


def _money_text(value: object) -> str | None:
    if value is None:
        return None
    return f"{Decimal(str(value)):.2f}"


def _iso_date(value: object) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _account_row(db: Connection, account_id: int) -> Any:
    return db.execute(
        text(
            f"""
            SELECT {_ACCOUNT_SELECT}
            FROM accounts a
            {_OPENING_JOIN}
            WHERE a.id = :account_id
            """
        ),
        {"account_id": account_id},
    ).mappings().one()


def _account_body(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "type": row["type"],
        "active": row["active"],
        "business": row["business"],
        "opening_balance": _money_text(row["opening_balance"]),
        "opening_as_of": _iso_date(row["opening_as_of"]),
        "first_statement_on": _iso_date(row["first_statement_on"]),
    }

router = APIRouter(prefix="/api/accounts")


@router.get("")
def list_accounts(
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    clauses = ["ua.user_id = :user_id"]
    params: dict[str, Any] = {"user_id": current_user["id"]}
    apply_household_account_limit(clauses, params, "a.id")
    rows = db.execute(
        text(
            f"""
            SELECT {_ACCOUNT_SELECT}
            FROM accounts a
            {_OPENING_JOIN}
            INNER JOIN user_accounts ua ON ua.account_id = a.id
            WHERE {' AND '.join(clauses)}
            ORDER BY a.id
            """
        ),
        params,
    ).mappings().all()
    return {
        "accounts": [
            {**_account_body(row), "first_ledger_month": first_ledger_month(db, row["id"])}
            for row in rows
        ]
    }


@router.post("")
def create_account(
    payload: AccountCreate,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    account_type = payload.type.strip().lower()
    if account_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="type must be checking, savings, or cash")
    opening_balance, opening_as_of = _parse_opening(payload.opening_balance, payload.opening_as_of)
    row = db.execute(
        text(
            """
            INSERT INTO accounts (name, type, active)
            VALUES (:name, :type, true)
            RETURNING id
            """
        ),
        {"name": _clean_account_name(payload.name), "type": account_type},
    ).mappings().one()
    grant_created_account(db, row["id"], current_user["id"])
    if opening_balance is not None:
        save_opening_balance(db, current_user["id"], row["id"], opening_balance, opening_as_of)
    return _account_body(_account_row(db, row["id"]))


@router.patch("/{account_id}")
def patch_account(
    account_id: int,
    payload: AccountPatch,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    require_owned_account(db, current_user["id"], account_id)
    current = _account_row(db, account_id)
    name = current["name"] if payload.name is None else _clean_account_name(payload.name)
    account_type = current["type"] if payload.type is None else payload.type.strip().lower()
    if account_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="type must be checking, savings, or cash")
    sent = payload.model_fields_set
    balance_in = current["opening_balance"] if "opening_balance" not in sent else payload.opening_balance
    as_of_in = current["opening_as_of"] if "opening_as_of" not in sent else payload.opening_as_of
    opening_balance, opening_as_of = _parse_opening(balance_in, as_of_in)
    db.execute(
        text(
            """
            UPDATE accounts
            SET name = :name,
                type = :type
            WHERE id = :account_id
            """
        ),
        {"account_id": account_id, "name": name, "type": account_type},
    )
    save_opening_balance(db, current_user["id"], account_id, opening_balance, opening_as_of)
    return _account_body(_account_row(db, account_id))


@router.post("/{account_id}/archive")
def archive_account(
    account_id: int,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """Hide the account from daily use. The row stays."""
    require_owned_account(db, current_user["id"], account_id)
    db.execute(
        text("UPDATE accounts SET active = false WHERE id = :account_id"),
        {"account_id": account_id},
    )
    return _account_body(_account_row(db, account_id))


@router.post("/client")
@mark_personal_onboarding
def post_client_account(
    payload: ClientAccountCreate,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return create_client_account(
        db,
        current_user["id"],
        payload.name,
        payload.type,
        payload.opening_balance,
        payload.opening_date,
    )


@router.post("/bank-feed")
@mark_personal_onboarding
def post_bank_feed(
    payload: BankFeedImport,
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    if current_user.get("deny_ledger_delete"):
        parsed = parse_bank_feed(payload.format, payload.content)
        if parsed.removed_pending_ids:
            refuse_ledger_delete(current_user)
    return import_bank_feed(
        db,
        current_user["id"],
        payload.account_id,
        payload.format,
        payload.content,
        payload.import_key,
    )


@router.get("/balances")
def get_balances(
    as_of: date | None = None,
    account_id: int | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return read_balances(
        db,
        current_user["id"],
        as_of=as_of,
        account_id=account_id,
        hide_business=agent_hides_business(current_user),
    )


@router.get("/{account_id}/owner-questions")
def get_owner_questions(
    account_id: int,
    month: str | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return owner_questions(db, current_user["id"], account_id, month=month)


@router.get("/{account_id}/transactions")
def get_account_transactions(
    account_id: int,
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    uncategorized: bool = False,
    limit: int = 50,
    offset: int = 0,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return read_account_transactions(
        db,
        current_user["id"],
        account_id,
        date_from=date_from,
        date_to=date_to,
        uncategorized=uncategorized,
        limit=limit,
        offset=offset,
        hide_business=agent_hides_business(current_user),
    )


@router.get("/{account_id}/month-summary")
def get_account_month_summary(
    account_id: int,
    month: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """Posted month activity for one granted account.

    Each category ``amount`` is the signed net outflow (``spent`` minus
    ``returned``). ``spent`` and ``returned`` stay on the row. ``remaining``
    is still budgeted minus ``spent``. ``ready_to_assign`` is the Budget-page
    figure for that month. This read does not open a budget month.
    """
    return read_month_summary(
        db,
        current_user["id"],
        account_id,
        month,
        hide_business=agent_hides_business(current_user),
    )


@router.get("/{account_id}/balance")
def get_balance(
    account_id: int,
    as_of: date | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    require_owned_account(
        db,
        current_user["id"],
        account_id,
        hide_business=agent_hides_business(current_user),
    )
    as_of_day = as_of or business_today()
    body = snapshot_payload(snapshot(db, account_id, as_of_day))
    payday = next_payday_date(db, account_id, as_of_day)
    body["projected_to_payday"] = (
        None if payday is None else str(projected(db, account_id, payday))
    )
    return {"account_id": account_id, **account_labels(db, account_id), **body}


@router.get("/{account_id}")
def get_account(
    account_id: int,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    require_owned_account(
        db,
        current_user["id"],
        account_id,
        hide_business=agent_hides_business(current_user),
    )
    body = _account_body(_account_row(db, account_id))
    body["first_ledger_month"] = first_ledger_month(db, account_id)
    return body
