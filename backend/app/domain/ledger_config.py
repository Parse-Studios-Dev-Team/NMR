"""Per-ledger (account) settings for the categorize rule layer and retro guard.

No row = defaults: new clients get the Conveniences default and the $25
fuel threshold, history-first on, and bulk retro applies refused (row-by-row
approval required) until an owner turns that off explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection


@dataclass(frozen=True)
class RuleConfig:
    cstore_default: bool = True  # c-store with no fuel signal -> Conveniences
    fuel_threshold: Decimal = Decimal("25")  # c-store charge >= this counts as fuel
    history_first: bool = True  # consistent same-payee history beats default rules
    require_row_approval: bool = True  # retro: no bulk apply on this ledger
    # C-store payees (lowercase substrings) that always default to Conveniences,
    # flagged, even when this ledger has no c-store default or history disagrees.
    cstore_force: tuple[str, ...] = ()


DEFAULT = RuleConfig()


def _row_to_config(row: Any) -> RuleConfig:
    return RuleConfig(cstore_default=bool(row["cstore_default"]), fuel_threshold=Decimal(str(row["fuel_threshold"])),
                      history_first=bool(row["history_first"]), require_row_approval=bool(row["require_row_approval"]),
                      cstore_force=tuple(x.strip().lower() for x in (row.get("cstore_force") or "").split(",") if x.strip()))


def configs_for(db: Connection, account_ids: Iterable[int]) -> dict[int, RuleConfig]:
    ids = sorted({int(a) for a in account_ids})
    if not ids:
        return {}
    rows: list[Any] = []
    if db.execute(text("SELECT to_regclass('ledger_rule_config')")).scalar() is not None:
        rows = db.execute(text("SELECT * FROM ledger_rule_config WHERE account_id IN :ids")
                          .bindparams(bindparam("ids", expanding=True)), {"ids": tuple(ids)}).mappings().all()
    found = {int(r["account_id"]): _row_to_config(dict(r)) for r in rows}
    return {a: found.get(a, DEFAULT) for a in ids}


def config_for_user(db: Connection, user_id: int, account_id: int | None = None) -> RuleConfig:
    """The rule config a categorize call uses: the given ledger, else the
    caller's ledgers (first configured one wins; all defaults if none)."""
    if account_id is not None:
        owned = db.execute(text("SELECT 1 FROM user_accounts WHERE user_id = :u AND account_id = :a"),
                           {"u": user_id, "a": account_id}).fetchone()
        return configs_for(db, [account_id]).get(account_id, DEFAULT) if owned else DEFAULT
    ids = db.execute(text("SELECT account_id FROM user_accounts WHERE user_id = :u ORDER BY account_id"),
                     {"u": user_id}).scalars().all()
    cfgs = configs_for(db, ids)
    for a in ids:
        if cfgs.get(a) is not None and cfgs[a] != DEFAULT:
            return cfgs[a]
    return DEFAULT


def set_config(db: Connection, account_id: int, **changes: Any) -> RuleConfig:
    current = configs_for(db, [account_id]).get(account_id, DEFAULT)
    merged = {**current.__dict__, **{k: v for k, v in changes.items() if v is not None}}
    merged["cstore_force"] = tuple(merged["cstore_force"])
    db.execute(text("""
        INSERT INTO ledger_rule_config (account_id, cstore_default, fuel_threshold, history_first,
                                        require_row_approval, cstore_force)
        VALUES (:account_id, :cstore_default, :fuel_threshold, :history_first, :require_row_approval, :cstore_force)
        ON CONFLICT (account_id) DO UPDATE SET cstore_default = EXCLUDED.cstore_default,
            fuel_threshold = EXCLUDED.fuel_threshold, history_first = EXCLUDED.history_first,
            require_row_approval = EXCLUDED.require_row_approval, cstore_force = EXCLUDED.cstore_force,
            updated_at = now()"""),
        {"account_id": account_id, **merged, "cstore_force": ",".join(merged["cstore_force"])})
    return RuleConfig(**merged)
