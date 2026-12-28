"""Daily scheduled-template sweep: keep the forecast window materialized.

GET /api/projection is read-only (NMR-449). It lists planned ledger rows, so
a scheduled payment only shows once ``materialize_account`` has inserted its
planned row. Before this sweep the only regular trigger was the Home page,
which POSTs /api/projection/apply for the account it shows. An account nobody
opened kept its old rows: when a monthly bill's date rolled past, the next
month's occurrence entered the 30-day window but was never inserted, so the
forecast (and every agent that reads it) dropped it. The lab forecast smoke
caught this as ``scheduled_not_dropped`` on 2026-11-23.

The sweep runs ``materialize_account`` once per business day for every
active owner of every account with an active template, the same call that
owner's Home page makes. A transfer's other leg is written on a later pass
only when the earlier pass recorded that it skipped that leg for lack of
access. An owner who removed the link is left unlinked. It writes nothing
those pages would not. Set ``NMR_SCHEDULED_SWEEP=off``
to disable it (tests do).
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import date
from typing import Callable

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today
from app.domain.scheduled import materialize_account

logger = logging.getLogger(__name__)

_OFF = {"0", "false", "no", "n", "off"}
DEFAULT_POLL_SECONDS = 300.0


def sweep_enabled() -> bool:
    return (os.environ.get("NMR_SCHEDULED_SWEEP") or "on").strip().lower() not in _OFF


def poll_seconds() -> float:
    raw = (os.environ.get("NMR_SCHEDULED_SWEEP_POLL_SECONDS") or "").strip()
    try:
        value = float(raw) if raw else DEFAULT_POLL_SECONDS
    except ValueError:
        return DEFAULT_POLL_SECONDS
    return value if value > 0 else DEFAULT_POLL_SECONDS


def sweep_targets(engine: Engine) -> list[tuple[int, int]]:
    """(account_id, user_id) for each owner of an account with an active template.

    Every active, non-automation owner/admin linked to the account is a pass,
    lowest id first. One owner may not be able to see a transfer's other
    account; a later pass for an owner who can see it writes that leg. The
    query reads grants only, not another user's ledger. An account with no
    such user is skipped: nobody could have opened it in the app either.
    Inactive accounts are left alone.
    """
    with engine.connect() as db:
        rows = db.execute(
            text(
                """
                SELECT DISTINCT s.account_id, u.id AS user_id
                FROM scheduled s
                INNER JOIN user_accounts ua ON ua.account_id = s.account_id
                INNER JOIN users u ON u.id = ua.user_id
                INNER JOIN accounts a ON a.id = s.account_id
                WHERE s.active = true
                  AND a.active = true
                  AND s.archived_at IS NULL
                  AND u.is_active = true
                  AND u.is_automation = false
                  AND u.role IN ('owner', 'admin', 'super_admin')
                ORDER BY s.account_id, u.id
                """
            )
        ).all()
    return [(int(row[0]), int(row[1])) for row in rows]


def sweep_scheduled(engine: Engine, today: date | None = None) -> dict[str, int]:
    """Materialize every account's forecast window. One transaction per owner.

    A failure on one pass is logged (type only, no data) and does not stop
    the others. ``accounts`` is how many accounts had a pass succeed.
    """
    today = today or business_today()
    succeeded: set[int] = set()
    failed = 0
    for account_id, user_id in sweep_targets(engine):
        try:
            with engine.begin() as db:
                materialize_account(db, account_id, today=today, user_id=user_id)
            succeeded.add(account_id)
        except Exception as exc:  # noqa: BLE001 - one account must not stop the rest
            failed += 1
            logger.warning("scheduled sweep: account skipped (%s)", type(exc).__name__)
    logger.info(
        "scheduled sweep %s: %d account(s), %d failed",
        today.isoformat(),
        len(succeeded),
        failed,
    )
    return {"accounts": len(succeeded), "failed": failed}


class DailySweep:
    """Runs ``sweep_scheduled`` at start and again whenever the business day changes."""

    def __init__(
        self,
        engine_factory: Callable[[], Engine],
        *,
        poll: float | None = None,
        today: Callable[[], date] = business_today,
        sweep: Callable[[Engine, date], object] = sweep_scheduled,
    ) -> None:
        self._engine_factory = engine_factory
        self._poll = poll if poll is not None else poll_seconds()
        self._today = today
        self._sweep = sweep
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_day: date | None = None

    def tick(self) -> bool:
        """Sweep if the business day changed since the last sweep. True when it ran."""
        day = self._today()
        if day == self.last_day:
            return False
        try:
            self._sweep(self._engine_factory(), day)
        except Exception as exc:  # noqa: BLE001 - retried on the next poll
            logger.warning("scheduled sweep failed (%s)", type(exc).__name__)
            return False
        self.last_day = day
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(self._poll)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="nmr-scheduled-sweep", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
