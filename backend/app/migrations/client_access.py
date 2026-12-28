"""T14: owner-approved account access grants and client offboarding.

``account_access_grants`` holds a request to link one user to one account.
An admin who is not already on that account cannot link anyone (including
themselves) directly; the request waits until a linked owner approves it,
the same shape as a QuickBooks/Xero client inviting an accountant. Every
link, unlink, request, decision, and offboarding step is written to the
append-only ``audit_log``.

``accounts.offboarded_at`` marks a client whose access was revoked in step
one of offboarding. Step two deletes the account rows. Additive only:
upgrade creates a table and a nullable column; downgrade drops them.
"""

UPGRADE_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS account_access_grants (
        id SERIAL PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        grantee_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        requested_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'approved', 'denied', 'expired', 'cancelled')),
        reason TEXT,
        decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        decided_at TIMESTAMPTZ,
        expires_at TIMESTAMPTZ NOT NULL DEFAULT (now() + interval '30 days'),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS account_access_grants_one_pending
        ON account_access_grants (account_id, grantee_user_id)
        WHERE status = 'pending'
    """,
    "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS offboarded_at TIMESTAMPTZ",
]

DOWNGRADE_STATEMENTS = [
    "DROP TABLE IF EXISTS account_access_grants",
    "ALTER TABLE accounts DROP COLUMN IF EXISTS offboarded_at",
]
