"""Who may reconcile without an owner password session.

``NMR_RECONCILE_CARVEOUT`` uses the same ``username#users.id=account_id``
pairs as ``NMR_LEDGER_WRITE_CARVEOUT``. Both go through
``app.domain.carveout_pairs``. A credential id is not a key. The route
still requires an editor agent and a live credential. Example shape only:

    NMR_RECONCILE_CARVEOUT=louis#15=11,louis#15=12

Unset, empty, or malformed grants nothing. Set the same value on the MCP
process. The ids above are not a secret and are not Louis's real user id.
"""

from __future__ import annotations

import os

from app.domain.carveout_pairs import pair_allowed, parse_carveout

ENV = "NMR_RECONCILE_CARVEOUT"


def configured_pairs() -> tuple[tuple[str, int, int], ...]:
    """Pairs from the environment. A missing or malformed value grants nothing."""
    return parse_carveout(os.environ.get(ENV))


def allows(username: object, user_id: object, account_id: object) -> bool:
    """True when this username and users.id are configured for this account."""
    return pair_allowed(username, user_id, account_id, configured_pairs())
