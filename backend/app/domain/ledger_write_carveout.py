"""Which editor may write which accounts.

``NMR_LEDGER_WRITE_CARVEOUT`` is ``username#user_id=account_id`` pairs,
separated by commas. Both the name and ``users.id`` come from the user row
behind the token. A credential id is not a key. Re-issuing a credential, or
deactivating and reactivating the user, keeps the same ``users.id``, so the
grant survives. Renaming the user, renaming someone else to that name, or
deleting and recreating the user does not. A live credential is still
required: ``credential_is_live`` refuses a revoked or stale token before
this list is consulted.

The ids below are the example shape, not a secret:

    NMR_LEDGER_WRITE_CARVEOUT=louis#15=11,louis#15=12

Unset, empty, whitespace, a wildcard, a missing ``#``, or any malformed
value grants nothing. The name, the user id, and the account are exact: no
prefix, no case fold, and no extra spaces. Settings reads the process
environment. No API can set or widen it.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from app.config import get_settings
from app.domain.carveout_pairs import POSTGRES_INT_MAX as _POSTGRES_INT_MAX
from app.domain.carveout_pairs import pair_allowed, parse_carveout
from app.domain.category_visibility import category_assignable
from app.migrations.business_account_flag import business_name_matches
from app.utils.account_access import household_account_ids

ENV = "NMR_LEDGER_WRITE_CARVEOUT"

# Ledger creates, the single-row delete, the import routes those jobs use,
# and the scheduled template edit / restore routes. Categorize stays with the
# owner except the louis household grant below. Dismiss, bulk remove, and
# schedule or account delete stay with the owner.
CARVED_ENDPOINTS = frozenset(
    {
        "post_ledger",
        "patch_ledger",
        "delete_ledger",
        "post_ledger_batch",
        "post_remove_import_batch",
        "post_bank_feed",
        "post_scheduled",
        "patch_scheduled",
        "post_match_occurrence",
        "post_skip_occurrence",
        "post_unmatch_occurrence",
        "post_unskip_occurrence",
    }
)

_LEDGER_PATCH_KEYS = frozenset(
    {
        "account_id",
        "amount",
        "occurred_on",
        "posted_on",
        "payee",
        "memo",
        "status",
        "processing",
        "splits",
        "debt_id",
        "transfer_account_id",
    }
)


def configured_pairs() -> tuple[tuple[str, int, int], ...]:
    """Pairs from settings. A missing or malformed value grants nothing."""
    return parse_carveout(get_settings().nmr_ledger_write_carveout)


def allows(username: object, user_id: object, account_id: object) -> bool:
    """True when this username and users.id are configured for this account."""
    return pair_allowed(username, user_id, account_id, configured_pairs())


def editor_request_allowed(
    conn: Connection,
    user_id: int,
    username: str,
    endpoint: str,
    path: str,
    body: dict | None,
    query_account: tuple[bool, int | None],
) -> bool:
    """True when every account this editor request touches is carved and linked.

    The configured name and users.id both have to match this user. A missing
    config, a different user, or an account that is not linked in
    user_accounts refuses the write. Refusal is decided here, before the
    route changes a row. The caller has already required a live credential.
    """
    if endpoint not in CARVED_ENDPOINTS or not isinstance(username, str) or type(user_id) is not int:
        return False
    pairs = configured_pairs()
    if not pairs:
        return False
    if endpoint == "delete_ledger":
        accounts = _delete_ledger_accounts(conn, user_id, path, query_account)
        if accounts is None:
            # The row is not on an account this user can see. The route answers 404.
            return True
    else:
        accounts = _accounts_for(conn, endpoint, path, body, query_account)
    if not accounts:
        return False
    ok = True
    for account_id in accounts:
        if not pair_allowed(username, user_id, account_id, pairs) or not _account_linked(
            conn, user_id, account_id
        ):
            ok = False
    return ok


def _as_account_id(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value <= 0 or value > _POSTGRES_INT_MAX:
        return None
    return value


def _account_linked(conn: Connection, user_id: int, account_id: int) -> bool:
    """The account exists and user_accounts grants it. Fail closed."""
    row = conn.execute(
        text(
            """
            SELECT 1
            FROM accounts a
            INNER JOIN user_accounts ua ON ua.account_id = a.id
            WHERE a.id = :account_id AND ua.user_id = :user_id
            """
        ),
        {"account_id": account_id, "user_id": user_id},
    ).fetchone()
    return row is not None


def _path_id(path: str, prefix: str) -> int | None:
    if not path.startswith(prefix):
        return None
    tail = path[len(prefix) :].strip("/")
    if not tail or "/" in tail or not tail.isdecimal():
        return None
    value = int(tail)
    if value <= 0 or value > _POSTGRES_INT_MAX:
        return None
    return value


def _walk_account_ids(value: object, found: list[int]) -> bool:
    """Collect account ids. False when a named account id is not a positive int.

    JSON null is "no account", not an id. Nested split legs and batch entries
    count. Strings are not parsed, so a bank-feed file is not an account list.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "account_id" or (isinstance(key, str) and key.endswith("_account_id")):
                if item is None:
                    continue
                parsed = _as_account_id(item)
                if parsed is None:
                    return False
                found.append(parsed)
                continue
            if not _walk_account_ids(item, found):
                return False
        return True
    if isinstance(value, list):
        return all(_walk_account_ids(item, found) for item in value)
    return True


def _debt_ids(body: dict | None, stored: object | None = None) -> set[int] | None:
    """Debt ids whose funding account this request can move. None refuses."""
    found: set[int] = set()
    if stored is not None:
        parsed = _as_account_id(stored)
        if parsed is None:
            return None
        found.add(parsed)
    if isinstance(body, dict) and "debt_id" in body and body.get("debt_id") is not None:
        parsed = _as_account_id(body.get("debt_id"))
        if parsed is None:
            return None
        found.add(parsed)
    return found


def _funding_accounts(conn: Connection, debt_ids: set[int]) -> set[int] | None:
    """Funding accounts for these debts. A missing debt or a null fund refuses."""
    accounts: set[int] = set()
    for debt_id in debt_ids:
        row = conn.execute(
            text("SELECT funding_account_id FROM debts WHERE id = :debt_id"),
            {"debt_id": debt_id},
        ).fetchone()
        if row is None:
            return None
        account = _as_account_id(row[0])
        if account is None:
            return None
        accounts.add(account)
    return accounts


def _query_accounts(query_account: tuple[bool, int | None], found: list[int]) -> bool:
    present, account_id = query_account
    if not present:
        return True
    if account_id is None:
        return False
    found.append(account_id)
    return True


def _accounts_for(
    conn: Connection,
    endpoint: str,
    path: str,
    body: dict | None,
    query_account: tuple[bool, int | None],
) -> set[int] | None:
    if endpoint == "post_ledger":
        return _post_ledger_accounts(conn, body, query_account)
    if endpoint == "patch_ledger":
        return _patch_ledger_accounts(conn, path, body, query_account)
    if endpoint == "post_ledger_batch":
        return _batch_accounts(conn, body, query_account)
    if endpoint == "post_remove_import_batch":
        return _import_remove_accounts(conn, body, query_account)
    if endpoint == "post_bank_feed":
        return _bank_feed_accounts(body, query_account)
    if endpoint == "post_scheduled":
        return _post_scheduled_accounts(conn, body, query_account)
    if endpoint == "patch_scheduled":
        return _patch_scheduled_accounts(conn, path, body, query_account)
    if endpoint in {
        "post_match_occurrence",
        "post_skip_occurrence",
        "post_unmatch_occurrence",
        "post_unskip_occurrence",
    }:
        return _occurrence_accounts(conn, body, query_account)
    return None


def _occurrence_accounts(
    conn: Connection,
    body: dict | None,
    query_account: tuple[bool, int | None],
) -> set[int] | None:
    """Accounts a match, skip, or unskip would touch.

    An unknown row refuses the editor write. The route still answers 404 for
    an owner who cannot see the row, because owners do not pass through here.
    """
    if not isinstance(body, dict):
        return None
    entry_ids: list[int] = []
    for key in ("entry_id", "bank_entry_id"):
        if key not in body or body.get(key) is None:
            continue
        parsed = _as_account_id(body.get(key))
        if parsed is None:
            return None
        entry_ids.append(parsed)
    if not entry_ids:
        return None
    found: list[int] = []
    for entry_id in entry_ids:
        row = conn.execute(
            text(
                """
                SELECT e.account_id, e.scheduled_id, c.account_id
                FROM ledger_entries e
                LEFT JOIN ledger_entries c ON c.id = e.linked_entry_id
                WHERE e.id = :entry_id
                """
            ),
            {"entry_id": entry_id},
        ).fetchone()
        if row is None:
            return set()
        for account in (row[0], row[2]):
            parsed = _as_account_id(account)
            if account is not None and parsed is None:
                return set()
            if parsed is not None:
                found.append(parsed)
        if row[1] is None:
            continue
        schedule = conn.execute(
            text(
                """
                SELECT account_id, transfer_account_id
                FROM scheduled
                WHERE id = :scheduled_id AND archived_at IS NULL
                """
            ),
            {"scheduled_id": int(row[1])},
        ).fetchone()
        if schedule is None:
            continue
        for account in schedule:
            parsed = _as_account_id(account)
            if account is not None and parsed is None:
                return set()
            if parsed is not None:
                found.append(parsed)
    if not _query_accounts(query_account, found):
        return set()
    if not found:
        return set()
    return set(found)


def _delete_ledger_accounts(
    conn: Connection,
    user_id: int,
    path: str,
    query_account: tuple[bool, int | None],
) -> set[int] | None:
    """Accounts a single-row delete would touch, or None when the row is not visible.

    None lets the route answer 404. A visible row includes its account, the
    transfer counterpart, and a live schedule's own account and transfer
    account. Every one of those has to be carved or the delete is refused.
    """
    entry_id = _path_id(path, "/api/ledger/")
    if entry_id is None:
        return None
    row = conn.execute(
        text(
            """
            SELECT e.account_id, e.scheduled_id, c.account_id, c.scheduled_id
            FROM ledger_entries e
            INNER JOIN user_accounts ua ON ua.account_id = e.account_id AND ua.user_id = :user_id
            LEFT JOIN ledger_entries c ON c.id = e.linked_entry_id
            WHERE e.id = :entry_id
            """
        ),
        {"entry_id": entry_id, "user_id": user_id},
    ).fetchone()
    if row is None:
        return None
    found: list[int] = []
    for account in (row[0], row[2]):
        parsed = _as_account_id(account)
        if account is not None and parsed is None:
            return set()
        if parsed is not None:
            found.append(parsed)
    for scheduled_id in (row[1], row[3]):
        if scheduled_id is None:
            continue
        schedule = conn.execute(
            text(
                """
                SELECT account_id, transfer_account_id
                FROM scheduled
                WHERE id = :scheduled_id AND archived_at IS NULL
                """
            ),
            {"scheduled_id": int(scheduled_id)},
        ).fetchone()
        if schedule is None:
            continue
        for account in schedule:
            parsed = _as_account_id(account)
            if account is not None and parsed is None:
                return set()
            if parsed is not None:
                found.append(parsed)
    if not _query_accounts(query_account, found):
        return set()
    if not found:
        return set()
    return set(found)


def _post_ledger_accounts(
    conn: Connection,
    body: dict | None,
    query_account: tuple[bool, int | None],
) -> set[int] | None:
    if not isinstance(body, dict):
        return None
    if "account_id" not in body or "amount" not in body or "occurred_on" not in body:
        return None
    found: list[int] = []
    if not _walk_account_ids(body, found) or not _query_accounts(query_account, found):
        return None
    if not found:
        return None
    debts = _debt_ids(body)
    if debts is None:
        return None
    funding = _funding_accounts(conn, debts)
    if funding is None:
        return None
    return set(found) | funding


def _patch_ledger_accounts(
    conn: Connection,
    path: str,
    body: dict | None,
    query_account: tuple[bool, int | None],
) -> set[int] | None:
    if not isinstance(body, dict) or not any(key in body for key in _LEDGER_PATCH_KEYS):
        return None
    entry_id = _path_id(path, "/api/ledger/")
    if entry_id is None:
        return None
    row = conn.execute(
        text(
            """
            SELECT e.account_id, e.linked_entry_id, e.debt_id, c.account_id
            FROM ledger_entries e
            LEFT JOIN ledger_entries c ON c.id = e.linked_entry_id
            WHERE e.id = :entry_id
            """
        ),
        {"entry_id": entry_id},
    ).fetchone()
    if row is None:
        return None
    stored = _as_account_id(row[0])
    if stored is None:
        return None
    if "account_id" in body:
        named = _as_account_id(body.get("account_id"))
        if named is None or named != stored:
            return None
    found: list[int] = [stored]
    if row[1] is not None:
        counterpart = _as_account_id(row[3])
        if counterpart is None:
            return None
        found.append(counterpart)
    if not _walk_account_ids(body, found) or not _query_accounts(query_account, found):
        return None
    debts = _debt_ids(body, row[2])
    if debts is None:
        return None
    funding = _funding_accounts(conn, debts)
    if funding is None:
        return None
    return set(found) | funding


def _string_ids(values: object) -> set[str] | None:
    if values is None:
        return set()
    if not isinstance(values, list):
        return None
    found: set[str] = set()
    for item in values:
        if not isinstance(item, str) or not item.strip() or item != item.strip():
            return None
        found.add(item)
    return found


def _batch_pending_ids(body: dict) -> set[str] | None:
    pending = _string_ids(body.get("removed_pending_ids"))
    if pending is None:
        return None
    entries = body.get("entries") or []
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("removed") is not True:
            continue
        client_id = entry.get("client_id")
        if isinstance(client_id, str) and client_id.strip() and client_id == client_id.strip():
            pending.add(client_id)
        elif client_id not in (None, ""):
            return None
        extra = entry.get("pending_transaction_id")
        if isinstance(extra, str) and extra.strip() and extra == extra.strip():
            pending.add(extra)
        elif extra not in (None, ""):
            return None
    return pending


def _counterpart_accounts(
    conn: Connection,
    account_id: int,
    *,
    pending_ids: set[str] | None = None,
    import_key: str | None = None,
    occurred_on_to: date | None = None,
) -> set[int] | None:
    """Accounts on the other side of rows this import can change."""
    if pending_ids is not None and not pending_ids and import_key is None:
        return set()
    sql = """
        SELECT c.account_id
        FROM ledger_entries e
        LEFT JOIN ledger_entries c ON c.id = e.linked_entry_id
        WHERE e.account_id = :account_id
          AND e.linked_entry_id IS NOT NULL
    """
    params: dict[str, object] = {"account_id": account_id}
    if import_key is not None:
        sql += " AND e.import_key = :import_key"
        params["import_key"] = import_key
        if occurred_on_to is not None:
            sql += " AND e.occurred_on <= :occurred_on_to"
            params["occurred_on_to"] = occurred_on_to
    elif pending_ids:
        sql += """
          AND e.source = 'import'
          AND (
            e.client_id = ANY(:pending_ids)
            OR e.pending_transaction_id = ANY(:pending_ids)
          )
        """
        params["pending_ids"] = list(pending_ids)
    else:
        return set()
    rows = conn.execute(text(sql), params).fetchall()
    accounts: set[int] = set()
    for row in rows:
        account = _as_account_id(row[0])
        if account is None:
            return None
        accounts.add(account)
    return accounts


def _batch_accounts(
    conn: Connection,
    body: dict | None,
    query_account: tuple[bool, int | None],
) -> set[int] | None:
    if not isinstance(body, dict) or "account_id" not in body or "import_key" not in body:
        return None
    found: list[int] = []
    if not _walk_account_ids(body, found) or not _query_accounts(query_account, found):
        return None
    account_id = _as_account_id(body.get("account_id"))
    if account_id is None or not found:
        return None
    pending = _batch_pending_ids(body)
    if pending is None:
        return None
    counterparts = _counterpart_accounts(conn, account_id, pending_ids=pending)
    if counterparts is None:
        return None
    return set(found) | counterparts


def _import_remove_accounts(
    conn: Connection,
    body: dict | None,
    query_account: tuple[bool, int | None],
) -> set[int] | None:
    if not isinstance(body, dict) or "account_id" not in body or "import_key" not in body:
        return None
    import_key = body.get("import_key")
    if not isinstance(import_key, str) or not import_key.strip():
        return None
    found: list[int] = []
    if not _walk_account_ids(body, found) or not _query_accounts(query_account, found):
        return None
    account_id = _as_account_id(body.get("account_id"))
    if account_id is None:
        return None
    occurred = body.get("occurred_on_to")
    occurred_on: date | None = None
    if isinstance(occurred, str):
        try:
            occurred_on = date.fromisoformat(occurred)
        except ValueError:
            return None
    elif occurred is not None:
        return None
    counterparts = _counterpart_accounts(
        conn,
        account_id,
        import_key=import_key,
        occurred_on_to=occurred_on,
    )
    if counterparts is None:
        return None
    return set(found) | counterparts


def _bank_feed_accounts(
    body: dict | None,
    query_account: tuple[bool, int | None],
) -> set[int] | None:
    if not isinstance(body, dict) or "account_id" not in body:
        return None
    if not isinstance(body.get("content"), str) or not isinstance(body.get("format"), str):
        return None
    found: list[int] = []
    # content is a file. Only the request's account_id fields count.
    shell = {key: value for key, value in body.items() if key != "content"}
    if not _walk_account_ids(shell, found) or not _query_accounts(query_account, found):
        return None
    if not found:
        return None
    return set(found)


def _post_scheduled_accounts(
    conn: Connection,
    body: dict | None,
    query_account: tuple[bool, int | None],
) -> set[int] | None:
    if not isinstance(body, dict):
        return None
    if "account_id" not in body or "payee" not in body or "amount" not in body:
        return None
    found: list[int] = []
    if not _walk_account_ids(body, found) or not _query_accounts(query_account, found):
        return None
    account_id = _as_account_id(body.get("account_id"))
    if account_id is None or not found:
        return None
    source = body.get("source_entry_id")
    if source is not None:
        source_id = _as_account_id(source)
        if source_id is None:
            return None
        row = conn.execute(
            text("SELECT account_id FROM ledger_entries WHERE id = :entry_id"),
            {"entry_id": source_id},
        ).fetchone()
        if row is None:
            return None
        source_account = _as_account_id(row[0])
        if source_account is None or source_account != account_id:
            return None
        found.append(source_account)
    debts = _debt_ids(body)
    if debts is None:
        return None
    funding = _funding_accounts(conn, debts)
    if funding is None:
        return None
    return set(found) | funding


def _patch_scheduled_accounts(
    conn: Connection,
    path: str,
    body: dict | None,
    query_account: tuple[bool, int | None],
) -> set[int] | None:
    if not isinstance(body, dict):
        return None
    scheduled_id = _path_id(path, "/api/scheduled/")
    if scheduled_id is None:
        return None
    row = conn.execute(
        text(
            """
            SELECT account_id, transfer_account_id, debt_id
            FROM scheduled
            WHERE id = :scheduled_id
            """
        ),
        {"scheduled_id": scheduled_id},
    ).fetchone()
    if row is None:
        return None
    stored = _as_account_id(row[0])
    if stored is None:
        return None
    if "account_id" in body:
        named = _as_account_id(body.get("account_id"))
        if named is None or named != stored:
            return None
    found: list[int] = [stored]
    transfer = _as_account_id(row[1]) if row[1] is not None else None
    if row[1] is not None and transfer is None:
        return None
    if transfer is not None:
        found.append(transfer)
    if not _walk_account_ids(body, found) or not _query_accounts(query_account, found):
        return None
    debts = _debt_ids(body, row[2])
    if debts is None:
        return None
    funding = _funding_accounts(conn, debts)
    if funding is None:
        return None
    return set(found) | funding


LOUIS_CATEGORY_USERNAME = "louis"
# Account 13 stays closed for louis even when the household allow list names it.
LOUIS_BLOCKED_ACCOUNT_ID = 13
_CATEGORY_BODY_KEYS = frozenset({"category", "category_id"})


def louis_category_accounts_allowed(
    conn: Connection,
    username: object,
    user_id: object,
    account_ids: set[int],
) -> bool:
    """True when louis may categorize every one of these accounts.

    The username is exact. This is not NMR_LEDGER_WRITE_CARVEOUT. Each account
    must be on the household allow list, linked in user_accounts, not account
    13, and neither flagged business nor named like a business book. An empty
    set grants nothing.
    """
    if username != LOUIS_CATEGORY_USERNAME or type(user_id) is not int or not account_ids:
        return False
    household = household_account_ids()
    if not household:
        return False
    for account_id in account_ids:
        if type(account_id) is not int or account_id not in household:
            return False
        if account_id == LOUIS_BLOCKED_ACCOUNT_ID or not _account_linked(conn, user_id, account_id):
            return False
        row = conn.execute(
            text("SELECT name, business FROM accounts WHERE id = :account_id"),
            {"account_id": account_id},
        ).fetchone()
        if row is None or bool(row[1]) or business_name_matches(row[0]):
            return False
    return True


def carved_editor_category_id_allowed(conn: Connection, path: str, body: dict | None) -> bool:
    """True when this carved patch does not send category_id, or the id is visible here.

    Missing, hidden, other-account, and archived ids are the same refusal.
    This does not return the category name.
    """
    if not isinstance(body, dict) or "category_id" not in body:
        return True
    entry_id = _path_id(path, "/api/ledger/")
    if entry_id is None:
        return False
    account_id = _entry_account_id(conn, entry_id)
    if account_id is None:
        return False
    return _louis_category_choice_allowed(
        conn,
        account_id,
        category_id=body.get("category_id"),
        name=body.get("category") if "category" in body else None,
    )


def _louis_category_choice_allowed(
    conn: Connection,
    account_id: int,
    *,
    category_id: object = None,
    name: object = None,
) -> bool:
    """Visible category for this account. Missing, hidden, and archived match."""
    named = name.strip() if isinstance(name, str) else ""
    numbered = category_id if type(category_id) is int and category_id > 0 else None
    if category_id is not None and numbered is None:
        return False
    if numbered is None and not named:
        return False
    if numbered is not None and not category_assignable(conn, account_id, category_id=numbered):
        return False
    if named and not category_assignable(conn, account_id, name=named):
        return False
    if numbered is not None and named:
        stored = conn.execute(
            text("SELECT name FROM categories WHERE id = :category_id AND archived = false"),
            {"category_id": numbered},
        ).scalar()
        if not isinstance(stored, str) or stored != named:
            return False
    return True


def louis_category_patch_allowed(
    conn: Connection,
    username: object,
    user_id: object,
    path: str,
    body: dict | None,
) -> bool:
    """A category-only ledger patch for the louis household grant."""
    if not isinstance(body, dict) or not set(body) or not set(body) <= _CATEGORY_BODY_KEYS:
        return False
    if "category" in body and (
        not isinstance(body.get("category"), str) or not str(body.get("category")).strip()
    ):
        return False
    category_id = body.get("category_id")
    if "category_id" in body and (type(category_id) is not int or category_id <= 0):
        return False
    if "category" not in body and "category_id" not in body:
        return False
    entry_id = _path_id(path, "/api/ledger/")
    if entry_id is None:
        return False
    account_id = _entry_account_id(conn, entry_id)
    if account_id is None:
        return False
    if not louis_category_accounts_allowed(conn, username, user_id, {account_id}):
        return False
    return _louis_category_choice_allowed(
        conn,
        account_id,
        category_id=body.get("category_id"),
        name=body.get("category"),
    )


def louis_categorize_allowed(
    conn: Connection,
    username: object,
    user_id: object,
    body: dict | None,
) -> bool:
    """POST /api/ledger/categorize for the louis household grant."""
    targets = _categorize_targets(conn, body)
    if targets is None:
        return False
    account_ids = {account_id for account_id, _category_id, _name in targets}
    if not louis_category_accounts_allowed(conn, username, user_id, account_ids):
        return False
    for account_id, category_id, name in targets:
        if not _louis_category_choice_allowed(conn, account_id, category_id=category_id, name=name):
            return False
    return True


def _entry_account_id(conn: Connection, entry_id: int) -> int | None:
    row = conn.execute(
        text("SELECT account_id FROM ledger_entries WHERE id = :entry_id"),
        {"entry_id": entry_id},
    ).fetchone()
    if row is None:
        return None
    return _as_account_id(row[0])


def _categorize_targets(
    conn: Connection, body: dict | None
) -> list[tuple[int, object, object]] | None:
    if not isinstance(body, dict):
        return None
    rows = body.get("rows")
    if not isinstance(rows, list) or not rows:
        return None
    entry_ids: list[int] = []
    for row in rows:
        if not isinstance(row, dict):
            return None
        entry_id = row.get("id")
        if type(entry_id) is not int or entry_id <= 0 or entry_id > _POSTGRES_INT_MAX:
            return None
        entry_ids.append(entry_id)
    found = conn.execute(
        text(
            """
            SELECT id, account_id
            FROM ledger_entries
            WHERE id IN :ids
            """
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": entry_ids},
    ).fetchall()
    by_id = {int(row[0]): _as_account_id(row[1]) for row in found}
    if set(by_id) != set(entry_ids):
        return None
    targets: list[tuple[int, object, object]] = []
    for row in rows:
        account_id = by_id[int(row["id"])]
        if account_id is None:
            return None
        targets.append((account_id, row.get("category_id"), row.get("category")))
    return targets
