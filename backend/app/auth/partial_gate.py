"""Partial Gate exact reads for a household agent session.

On only when ``NMR_PRIVACY_GATE`` is ``partial``, the deployment is personal,
the caller is an agent or automation token, and the account is on
``NMR_HOUSEHOLD_ACCOUNT_IDS``. Password sessions and Full Gate stay unchanged.
"""

from __future__ import annotations

import os
from typing import Any

from app.auth.personal_deployment import personal_deployment
from app.utils.account_access import household_account_ids, household_account_visible

ENV = "NMR_PRIVACY_GATE"
PARTIAL = "partial"


def requested() -> bool:
    return (os.environ.get(ENV) or "").strip().lower() == PARTIAL


def exact_account(current_user: dict[str, Any], account_id: int) -> bool:
    """True when this agent may see exact figures for one in-scope account."""
    if not requested() or not personal_deployment():
        return False
    if not (current_user.get("is_agent") or current_user.get("is_automation")):
        return False
    if not household_account_ids():
        return False
    return household_account_visible(int(account_id))
