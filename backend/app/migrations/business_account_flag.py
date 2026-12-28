"""Backfill accounts.business from the account name.

accounts.business is NOT NULL and defaults to false. The name backfill runs
once, guarded by schema_flags.business_account_flag_backfill. It marks an
account whose name contains business, LLC, Inc, Parse, or Studios, ignoring
case. Later startups leave a manual correction in place.

The deployer must verify the flags on the real database after that first
startup. A business book whose name does not contain those words stays false
until someone sets the flag. A personal account whose name happens to contain
one of those words is marked true and must be corrected.
"""

BUSINESS_NAME_TERMS = ("business", "llc", "inc", "parse", "studios")

UPGRADE_STATEMENTS = [
    """
    DO $do$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM schema_flags
            WHERE name = 'business_account_flag_backfill'
        ) THEN
            UPDATE accounts
            SET business = true
            WHERE name ILIKE '%business%'
               OR name ILIKE '%llc%'
               OR name ILIKE '%inc%'
               OR name ILIKE '%parse%'
               OR name ILIKE '%studios%';
            INSERT INTO schema_flags (name)
            VALUES ('business_account_flag_backfill');
        END IF;
    END
    $do$
    """,
]


def business_name_matches(name: object) -> bool:
    """True when the account name contains one of the backfill terms."""
    if not isinstance(name, str):
        return False
    folded = name.casefold()
    return any(term in folded for term in BUSINESS_NAME_TERMS)
