"""Partial Gate: exact household books for a non-owner MCP session.

On only when all of these hold. Anything else stays on the masked path.

- ``NMR_PRIVACY_GATE`` is exactly ``partial`` after strip and lower.
- ``GET /health`` / env say this backend is the personal deployment.
- ``NMR_HOUSEHOLD_ACCOUNT_IDS`` is a non-empty allow list.

``NMR_PRIVACY_GATE=off`` does not turn this on. Full Gate stays masked.
Account ids outside the allow list stay blocked. Cross-account transfers
to those ids stay redacted by ``local_read.project_read``.
"""

from __future__ import annotations

import os

import local_read
import personal_mode

ENV = "NMR_PRIVACY_GATE"
PARTIAL = "partial"


def requested() -> bool:
    """True only for the exact Partial Gate label."""
    return (os.environ.get(ENV) or "").strip().lower() == PARTIAL


def active() -> bool:
    """True when this process may return exact in-scope household books."""
    if not requested():
        return False
    if not personal_mode.personal_deployment():
        return False
    return bool(local_read.household_account_ids())
