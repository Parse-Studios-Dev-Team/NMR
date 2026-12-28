"""V2 household roles. `is_automation` is a flag, not a role.

| Role         | Job                                                              |
| ------------ | ---------------------------------------------------------------- |
| super_admin  | Bootstrap; provision any human role; manage other admins         |
| admin        | Provision / update / deactivate owner, editor, viewer; link accounts |
| owner        | Full write on linked accounts, including that owner's own agent  |
| editor       | Read linked accounts. An editor agent may assign or rebalance envelopes on those accounts. Ledger, import, and scheduled writes need NMR_LEDGER_WRITE_CARVEOUT for that username and users.id, plus a live credential. deny_ledger_delete refuses that user's ledger deletes and leaves create, read, and update. NMR_FLOOR_WRITE_CARVEOUT may name louis and that users.id for PUT /api/floor/policy only. |
| viewer       | Read snapshot / ledger / budget only                             |
| arch         | Architecture notebook (NMR-288). No household writes.            |

Signed export (NMR-281 / NMR-355) is owner/admin/super_admin/arch, plus the
`is_automation` accountant. Human viewers and editors stay 403. Backup status
(NMR-348) is owner/admin/super_admin/arch only. Viewers read. System info
uses that same set and returns version, build date, database, and backup
status. It does not return commit text.

The account owner and an agent credential issued for that owner may write
the owner's linked accounts. An editor agent may assign or rebalance
envelopes only when user_accounts links that editor to the account.
An editor agent may POST or PATCH a ledger row, run a ledger import, or
edit a scheduled template only when NMR_LEDGER_WRITE_CARVEOUT lists that
user's username and users.id for every account the request touches and
the credential is live. An editor agent whose username is exactly louis
may categorize rows and send a category-only ledger patch on accounts in
NMR_HOUSEHOLD_ACCOUNT_IDS that are linked in user_accounts, not account 13,
and neither flagged accounts.business nor named with business, LLC, Inc,
Parse, or Studios. That grant is not NMR_LEDGER_WRITE_CARVEOUT,
so the same agent stays refused for payee edits, deletes, imports, and splits.
The category must already be visible on that account: unused and not archived,
or already used there. A missing, hidden, or archived category is the same
refusal and the response does not name it. Any other editor stays refused
for those category-only calls. A carved editor who includes category_id on
a ledger patch gets that same refusal when the id is missing, hidden, used
only on another account, or archived. NMR_FLOOR_WRITE_CARVEOUT may list louis and that
users.id, and then only that editor agent may PUT the floor policy. That
one route stores the Cash Floor and the emergency floor. It does not open
floor transfers or any other write. Ledger DELETE, import-batch remove, a batch or
bank feed that drops rows, unlinking or retargeting a transfer, pausing a
schedule that still has planned rows, fulfilling a planned row, and
rewriting a debt's planned rows are refused when that user's
deny_ledger_delete is true. The column defaults to false. Password editors, viewers,
arch, the automation accountant, and any other agent's credential are refused
by the owner-write gate before a route runs. NMR_DEPLOYMENT=personal, the
exact string, is the only exception, and it is the registered account-create
and bank-feed routes for that automation user, plus the bootstrap admin's own
agent (that login is the household owner). A feed ``removed`` id and a
pending id that would change an existing amount stay refused. Do not promote
an editor or the automation user to `owner`.
"""

from typing import Any, Literal

from fastapi import HTTPException, status

Role = Literal["super_admin", "admin", "owner", "editor", "viewer", "arch"]

HUMAN_ROLES: frozenset[str] = frozenset(
    {"super_admin", "admin", "owner", "editor", "viewer", "arch"}
)
USER_MANAGERS: frozenset[str] = frozenset({"super_admin", "admin"})
ADMIN_ROLES: frozenset[str] = frozenset({"super_admin", "admin"})
PROTECTED_ROLES: frozenset[str] = frozenset({"super_admin", "admin", "arch"})
# Manage Users does not offer changing someone into these roles.
MANAGE_USERS_HIDDEN_ROLES: frozenset[str] = frozenset({"super_admin", "arch"})
LEDGER_WRITERS: frozenset[str] = frozenset({"super_admin", "admin", "owner"})
STATEMENT_WRITERS: frozenset[str] = frozenset({"super_admin", "admin", "owner"})
NOTEBOOK_ROLES: frozenset[str] = frozenset({"super_admin", "arch"})
EXPORT_ROLES: frozenset[str] = frozenset({"super_admin", "admin", "owner", "arch"})
BACKUP_ROLES: frozenset[str] = frozenset({"super_admin", "admin", "owner", "arch"})
# Same household operators as backup status. Viewers and editors are refused.
SYSTEM_ROLES: frozenset[str] = BACKUP_ROLES


def require_role(current_user: dict[str, Any], allowed: frozenset[str]) -> dict[str, Any]:
    if current_user["role"] not in allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
    return current_user


def require_write(current_user: dict[str, Any], allowed: frozenset[str]) -> dict[str, Any]:
    if current_user.get("is_automation"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
    return require_role(current_user, allowed)


# viewer < editor < owner < admin. arch sits with admin: an admin cannot manage
# an architect. super_admin is above every role and may also manage a peer
# super_admin; the last-super-admin guard still blocks demoting the last one.
_ROLE_RANK = {
    "viewer": 1,
    "editor": 2,
    "owner": 3,
    "arch": 4,
    "admin": 4,
    "super_admin": 5,
}


def outranks(actor_role: str, target_role: str) -> bool:
    """True when this manager may change the target user.

    A super_admin may manage every human, including another super_admin.
    Every other manager must sit strictly above the target, so an admin cannot
    edit, reset, or re-credential an admin, an architect, or a super_admin.
    """
    if actor_role == "super_admin":
        return target_role in HUMAN_ROLES
    return _ROLE_RANK.get(actor_role, 0) > _ROLE_RANK.get(target_role, 0)


def can_assign_role(actor_role: str, target_role: str) -> bool:
    if target_role not in HUMAN_ROLES:
        return False
    if actor_role == "super_admin":
        return True
    if actor_role == "admin":
        return target_role not in PROTECTED_ROLES
    return False
