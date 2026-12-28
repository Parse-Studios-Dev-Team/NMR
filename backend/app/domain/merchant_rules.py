"""Deterministic merchant rules that run before neighbor voting / the model.

Two tiers:

* ``fixed``: pure fuel / EV-charging merchants. Their charges are fuel, so the
  rule sets the suggested category even when history disagrees (history that
  disagrees is a mis-filing candidate and the row is flagged for review).
* ``hint``: convenience stores that also sell fuel (Circle K, Wawa, RaceTrac,
  7-Eleven, ...). These are NOT hard-mapped: most of these charges are food,
  nicotine or medication. A fuel memo or a pump-sized amount only adds a hint,
  and the row always comes back needs_review.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

FUEL_CATEGORY = "Vehicle"
# Non-fuel purchases at gas stations and convenience stores (soda, gum, nicotine
# lozenges). Dining is meals only.
CONVENIENCE_CATEGORY = "Conveniences"
# A purchase this small at a fuel brand with no fuel memo is treated as in-store.
IN_STORE_MAX = Decimal("10")

# Pure fuel brands and EV charging networks (word-boundary matched on payee).
_FIXED_FUEL = [
    r"shell", r"exxon", r"exxonmobil", r"mobil", r"bp", r"amoco", r"chevron", r"texaco",
    r"sunoco", r"citgo", r"marathon", r"valero", r"phillips\s*66", r"conoco", r"sinclair",
    r"arco", r"gulf oil",
    r"tesla\s*super\s*charg\w*", r"supercharg\w*", r"electrify america", r"chargepoint",
    r"evgo", r"blink charging",
]
# Convenience stores that also sell fuel: hint only, never hard-mapped.
_CSTORE_FUEL = [
    r"circle\s*k", r"wawa", r"racetrac", r"race\s*trac", r"7[\s\-]?eleven", r"7[\s\-]?11",
    r"quik\s*trip", r"sheetz", r"speedway", r"casey'?s general", r"murphy\s*usa",
    r"pilot travel", r"flying\s*j", r"love'?s", r"kwik\s*trip", r"kum\s*&\s*go", r"thorntons", r"buc-?ee'?s",
    r"cumberland farms", r"stewart'?s shops", r"maverik", r"holiday stationstores",
]

_FIXED_RE = re.compile(r"(?<![a-z0-9])(?:" + "|".join(_FIXED_FUEL) + r")(?![a-z0-9])", re.I)
_CSTORE_RE = re.compile(r"(?<![a-z0-9])(?:" + "|".join(_CSTORE_FUEL) + r")(?![a-z0-9])", re.I)
# Words that mean the payee is not the fuel brand ("Shell Shack Seafood").
_NOT_FUEL_RE = re.compile(r"\b(shack|seafood|restaurant|grill|cafe|pizza|bar|bistro|kitchen|tavern|salon)\b", re.I)
_EV_RE = re.compile(r"supercharg|electrify|chargepoint|evgo|blink", re.I)
_FUEL_MEMO_RE = re.compile(r"\b(fuel|gas(?:oline)?|unleaded|diesel|pump\s*#?\d*|regular|premium)\b", re.I)
# Pump-sized purchase: a plain c-store snack run is small; a fill-up usually is not.
PUMP_SIZED_MIN = Decimal("25")


@dataclass(frozen=True)
class RuleHit:
    kind: str  # "fixed" | "hint"
    category: str | None
    label: str  # human text for the reason, no ids / amounts
    fuel_memo: bool = False  # convenience store with an explicit fuel/gas memo
    forced: bool = False  # ledger forces this c-store to Conveniences (beats history)


def match_merchant(payee: str | None, memo: str | None, amount: Decimal, *, cstore_default: bool = True,
                   fuel_threshold: Decimal = PUMP_SIZED_MIN, cstore_force: tuple[str, ...] = ()) -> RuleHit | None:
    """fixed: fuel brand with a fuel signal (or no in-store signal) -> Vehicle.
    hint: always flagged for review. Convenience store with a fuel memo or a
    pump-sized amount -> Vehicle; with no fuel signal -> Conveniences. A
    small fuel-brand purchase without a fuel memo -> Conveniences."""
    text = str(payee or "")
    fuel_memo = bool(_FUEL_MEMO_RE.search(str(memo or "")))
    outflow = amount < 0
    if _FIXED_RE.search(text) and not _CSTORE_RE.search(text) and not _NOT_FUEL_RE.search(text):
        if outflow and abs(amount) < IN_STORE_MAX and not fuel_memo and not _EV_RE.search(text):
            return RuleHit("hint", CONVENIENCE_CATEGORY, "small purchase at a fuel station with no fuel signal")
        return RuleHit("fixed", FUEL_CATEGORY, "fuel merchant rule", fuel_memo=fuel_memo)
    if _CSTORE_RE.search(text):
        pump_sized = outflow and abs(amount) >= fuel_threshold
        if fuel_memo:
            return RuleHit("hint", FUEL_CATEGORY, "fuel memo at a convenience store", fuel_memo=True)
        if pump_sized:
            return RuleHit("hint", FUEL_CATEGORY, "pump-sized amount at a convenience store that sells fuel")
        low = text.casefold()
        if any(f and f in low for f in cstore_force):
            return RuleHit("hint", CONVENIENCE_CATEGORY, "convenience store set to Conveniences on this ledger",
                           forced=True)
        if not cstore_default:
            return RuleHit("hint", None, "convenience store purchase with no fuel signal")
        return RuleHit("hint", CONVENIENCE_CATEGORY, "convenience store purchase with no fuel signal")
    return None
