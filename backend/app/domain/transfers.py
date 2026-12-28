"""Personal to Business Checking transfers are not reseeded.

``repair_checking_transfer_orphans`` used to delete planned orphans, insert
the monthly template, and materialize another set of rows. Calling it on a
later startup recreated a template the owner had archived. It is a no-op now.
It does not delete live rows. That deletion is a separate manual step.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.engine import Connection

PERSONAL_NAME = "Personal Checking"


def repair_checking_transfer_orphans(db: Connection) -> dict[str, Any]:
    """Do not recreate personal-to-business templates or their planned rows."""
    del db
    return {
        "repaired": False,
        "reason": "personal_to_business_not_reseeded",
        "deleted": 0,
        "scheduled_id": None,
    }
