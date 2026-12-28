"""JWT revocation columns and blocklist.

Existing users keep version 0. Upgrade is additive. Downgrade drops the
new table and column and leaves user rows in place. A second upgrade is a
no-op.
"""

UPGRADE_STATEMENTS = [
    """
    ALTER TABLE users
        ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 0
    """,
    """
    CREATE TABLE IF NOT EXISTS revoked_access_tokens (
        jti VARCHAR(36) PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        expires_at TIMESTAMPTZ NOT NULL,
        revoked_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_revoked_access_tokens_user
        ON revoked_access_tokens (user_id)
    """,
]

DOWNGRADE_STATEMENTS = [
    "DROP TABLE IF EXISTS revoked_access_tokens",
    "ALTER TABLE users DROP COLUMN IF EXISTS token_version",
]
