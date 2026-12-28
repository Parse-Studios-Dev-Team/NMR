"""Per-user agent credentials. Plaintext is returned once; only the hash is stored."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
from datetime import UTC, datetime
from pathlib import Path
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.auth.personal_deployment import personal_deployment
from app.committed_secrets import (
    AGENT_SECRET_FIXTURES,
    AGENT_SECRET_PLACEHOLDERS,
    OWNER_AGENT_EXAMPLE,
    secret_rule_error,
)
from app.config import get_settings

logger = logging.getLogger(__name__)

_POSTGRES_INT_MAX = 2_147_483_647
AGENT_SECRET_NAMES = ("NMR_AGENT_SECRET", "NMR_AGENT_SECRET_PREV")


def hash_agent_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def agent_secret_rule_error(name: str, value: str) -> str | None:
    """The startup/auth rule, or None when this value may be used.

    The message names the variable and the rule. It does not include the value.
    """
    return secret_rule_error(
        name,
        value,
        placeholders=AGENT_SECRET_PLACEHOLDERS,
        fixtures=AGENT_SECRET_FIXTURES,
    )


def validate_agent_secrets() -> None:
    """Fail closed at startup when a configured env agent secret breaks the rule."""
    errors: list[str] = []
    for name in AGENT_SECRET_NAMES:
        if name not in os.environ:
            continue
        message = agent_secret_rule_error(name, os.environ[name])
        if message is None:
            continue
        logger.error("%s", message)
        errors.append(message)
    if errors:
        raise RuntimeError("; ".join(errors))


def configured_agent_secret(name: str) -> str | None:
    """The env value when it meets the rule. Invalid values are logged and ignored."""
    if name not in os.environ:
        return None
    raw = os.environ[name]
    message = agent_secret_rule_error(name, raw)
    if message is not None:
        logger.error("%s", message)
        return None
    return raw.strip()


def env_credential_id(secret: str, *, key: str | None = None) -> str:
    """Fingerprint of an env secret, keyed by SECRET_KEY. Not the secret."""
    server_key = key if key is not None else get_settings().secret_key
    if not server_key:
        raise RuntimeError("SECRET_KEY is not configured")
    digest = hmac.new(server_key.encode(), secret.encode(), hashlib.sha256).hexdigest()
    return digest[:32]


def _issued_deployment() -> str:
    """The mode this process is in while it stores a new credential."""
    return "personal" if personal_deployment() else "customer"


def issue_agent_credential(db: Connection, user_id: int) -> str:
    """Rotate the active credential. The previous plaintext stops working."""
    plaintext = secrets.token_urlsafe(32)
    db.execute(
        text(
            """
            UPDATE user_agent_credentials
            SET revoked_at = now()
            WHERE user_id = :user_id AND revoked_at IS NULL
            """
        ),
        {"user_id": user_id},
    )
    db.execute(
        text(
            """
            INSERT INTO user_agent_credentials (user_id, secret_hash, issued_deployment)
            VALUES (:user_id, :secret_hash, :issued_deployment)
            """
        ),
        {
            "user_id": user_id,
            "secret_hash": hash_agent_secret(plaintext),
            "issued_deployment": _issued_deployment(),
        },
    )
    return plaintext


def revoke_agent_credential(db: Connection, user_id: int) -> bool:
    result = db.execute(
        text(
            """
            UPDATE user_agent_credentials
            SET revoked_at = now()
            WHERE user_id = :user_id AND revoked_at IS NULL
            """
        ),
        {"user_id": user_id},
    )
    return result.rowcount > 0


def active_agent_credential(db: Connection, secret: str) -> tuple[int, str] | None:
    """Active user id and credential row id. Automation users never match.

    The row id stays put until that secret is rotated or revoked.
    """
    row = db.execute(
        text(
            """
            SELECT u.id, c.id
            FROM user_agent_credentials c
            INNER JOIN users u ON u.id = c.user_id
            WHERE c.secret_hash = :secret_hash
              AND c.revoked_at IS NULL
              AND u.is_active = true
              AND u.is_automation = false
            """
        ),
        {"secret_hash": hash_agent_secret(secret)},
    ).fetchone()
    if row is None:
        return None
    return int(row[0]), str(row[1])


def credential_issued_deployment(db: Connection, user_id: int, credential_id: str) -> str | None:
    """Mode stored when this credential row was issued. Missing rows are None."""
    if not credential_id.isdecimal():
        return None
    row_id = int(credential_id)
    if row_id <= 0 or row_id > _POSTGRES_INT_MAX:
        return None
    row = db.execute(
        text(
            """
            SELECT issued_deployment
            FROM user_agent_credentials
            WHERE id = :credential_id
              AND user_id = :user_id
              AND revoked_at IS NULL
            """
        ),
        {"credential_id": row_id, "user_id": user_id},
    ).fetchone()
    if row is None or row[0] is None:
        return None
    return str(row[0])


def _matches_configured_env_secret(credential_id: str) -> bool:
    """True when the id is the fingerprint of NMR_AGENT_SECRET or NMR_AGENT_SECRET_PREV."""
    for name in AGENT_SECRET_NAMES:
        secret = configured_agent_secret(name)
        if secret is None:
            continue
        expected = env_credential_id(secret)
        if len(credential_id) != len(expected):
            continue
        if hmac.compare_digest(credential_id, expected):
            return True
    return False


def _active_automation_user(db: Connection, user_id: int) -> bool:
    row = db.execute(
        text(
            """
            SELECT 1
            FROM users
            WHERE id = :user_id AND is_automation = true AND is_active = true
            """
        ),
        {"user_id": user_id},
    ).fetchone()
    return row is not None


def credential_is_live(db: Connection, user_id: int, credential_id: str) -> bool:
    """The credential row or env secret is still active for this user.

    A revoked row and an id that was never issued are both false.
    An env fingerprint is live only for the active automation user, and only
    while it matches NMR_AGENT_SECRET or NMR_AGENT_SECRET_PREV.
    The ledger carve-out calls this before it will match a user.
    """
    if _matches_configured_env_secret(credential_id):
        return _active_automation_user(db, user_id)
    if not credential_id.isdecimal():
        return False
    row_id = int(credential_id)
    if row_id <= 0 or row_id > _POSTGRES_INT_MAX:
        return False
    row = db.execute(
        text(
            """
            SELECT 1
            FROM user_agent_credentials
            WHERE id = :credential_id
              AND user_id = :user_id
              AND revoked_at IS NULL
            """
        ),
        {"credential_id": row_id, "user_id": user_id},
    ).fetchone()
    return row is not None


OWNER_AGENT_SECRET = "NMR_OWNER_AGENT_SECRET"
OWNER_SECRET_FILE_ENV = "NMR_OWNER_AGENT_SECRET_FILE"
DEFAULT_OWNER_SECRET_FILE = "/run/nmr-owner/owner-agent-secret"


def owner_secret_file() -> Path:
    return Path(os.environ.get(OWNER_SECRET_FILE_ENV, DEFAULT_OWNER_SECRET_FILE))


def _bootstrap_user_id(db: Connection) -> int | None:
    username = get_settings().default_admin_username
    row = db.execute(
        text(
            """
            SELECT id FROM users
            WHERE username = :username
              AND is_automation = false
              AND is_active = true
            """
        ),
        {"username": username},
    ).fetchone()
    if row is None:
        return None
    return int(row[0])


def _revoke_published_owner_secret(db: Connection, user_id: int) -> None:
    """The example secret stops working in every mode, including customer."""
    db.execute(
        text(
            """
            UPDATE user_agent_credentials
            SET revoked_at = now()
            WHERE user_id = :user_id
              AND revoked_at IS NULL
              AND secret_hash = :secret_hash
            """
        ),
        {"user_id": user_id, "secret_hash": hash_agent_secret(OWNER_AGENT_EXAMPLE)},
    )


def _active_owner_credential(db: Connection, user_id: int) -> bool:
    row = db.execute(
        text(
            """
            SELECT id FROM user_agent_credentials
            WHERE user_id = :user_id AND revoked_at IS NULL
            LIMIT 1
            """
        ),
        {"user_id": user_id},
    ).fetchone()
    return row is not None


def _refuse_owner_symlink(path: Path) -> None:
    if path.is_symlink():
        raise RuntimeError("NMR_OWNER_AGENT_SECRET_FILE must not be a symlink")


def _refuse_secrets_directory(path: Path) -> None:
    """The secrets directory itself must be a real directory, not a link."""
    if path.parent.is_symlink():
        raise RuntimeError("NMR_OWNER_AGENT_SECRET_FILE directory must not be a symlink")


def _refuse_owner_hard_link(path: Path) -> None:
    """chmod on a hard link would change the other name too."""
    if path.is_symlink() or not path.exists():
        return
    if path.stat().st_nlink > 1:
        raise RuntimeError("NMR_OWNER_AGENT_SECRET_FILE must not be a hard link")


def _force_owner_mode(path: Path) -> None:
    _refuse_secrets_directory(path)
    _refuse_owner_symlink(path)
    _refuse_owner_hard_link(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)


def _read_owner_secret_file(path: Path) -> str | None:
    _refuse_secrets_directory(path)
    _refuse_owner_symlink(path)
    if not path.is_file():
        return None
    _refuse_owner_hard_link(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fchmod(fd, 0o600)
        chunks: list[bytes] = []
        while True:
            block = os.read(fd, 4096)
            if not block:
                break
            chunks.append(block)
    finally:
        os.close(fd)
    return b"".join(chunks).decode("utf-8").strip()


def _write_owner_secret(secret: str) -> Path:
    """Write the secret as a new 0600 file, then replace the destination.

    A symlink is refused. An existing mode is not kept. A failed replace
    leaves the previous file in place and removes the temporary file.
    """
    path = owner_secret_file()
    _refuse_secrets_directory(path)
    _refuse_owner_symlink(path)
    _refuse_owner_hard_link(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    _refuse_owner_symlink(tmp)
    if tmp.is_file():
        tmp.unlink()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(tmp, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        payload = (secret + "\n").encode("utf-8")
        written = 0
        while written < len(payload):
            written += os.write(fd, payload[written:])
        os.fsync(fd)
    except Exception:
        os.close(fd)
        tmp.unlink(missing_ok=True)
        raise
    os.close(fd)
    try:
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    _force_owner_mode(path)
    return path


def _usable_file_secret() -> str | None:
    path = owner_secret_file()
    current = _read_owner_secret_file(path)
    if not current or current == OWNER_AGENT_EXAMPLE:
        return None
    if agent_secret_rule_error(OWNER_AGENT_SECRET, current) is not None:
        return None
    return current


def _latest_active_created_at(db: Connection, user_id: int) -> datetime | None:
    row = db.execute(
        text(
            """
            SELECT created_at
            FROM user_agent_credentials
            WHERE user_id = :user_id AND revoked_at IS NULL
            ORDER BY created_at DESC
            LIMIT 1
            """
        ),
        {"user_id": user_id},
    ).fetchone()
    if row is None:
        return None
    created = row[0]
    if not isinstance(created, datetime):
        return None
    if created.tzinfo is None:
        return created.replace(tzinfo=UTC)
    return created


def _align_owner_file(db: Connection, user_id: int, secret: str, path: Path) -> None:
    """Make the database match a usable owner file, when that file is newer.

    A rotation that wrote the file and then failed the commit leaves the file
    ahead of the credential. Boot installs that file. A credential issued
    after the file was written stays; the older file does not replace it.
    A matching row that predates issued_deployment is stamped personal so a
    household that already booted personal keeps its owner agent.
    """
    row = db.execute(
        text(
            """
            SELECT issued_deployment
            FROM user_agent_credentials
            WHERE user_id = :user_id
              AND revoked_at IS NULL
              AND secret_hash = :secret_hash
            """
        ),
        {"user_id": user_id, "secret_hash": hash_agent_secret(secret)},
    ).fetchone()
    if row is not None:
        if row[0] is None and personal_deployment():
            db.execute(
                text(
                    """
                    UPDATE user_agent_credentials
                    SET issued_deployment = 'personal'
                    WHERE user_id = :user_id
                      AND revoked_at IS NULL
                      AND secret_hash = :secret_hash
                      AND issued_deployment IS NULL
                    """
                ),
                {"user_id": user_id, "secret_hash": hash_agent_secret(secret)},
            )
        return
    created = _latest_active_created_at(db, user_id)
    if created is not None and path.stat().st_mtime < created.timestamp() - 1:
        return
    db.execute(
        text(
            """
            UPDATE user_agent_credentials
            SET revoked_at = now()
            WHERE user_id = :user_id AND revoked_at IS NULL
            """
        ),
        {"user_id": user_id},
    )
    _install_owner_secret(db, user_id, secret)


def _install_owner_secret(db: Connection, user_id: int, secret: str) -> None:
    if _active_owner_credential(db, user_id):
        return
    db.execute(
        text(
            """
            INSERT INTO user_agent_credentials (user_id, secret_hash, issued_deployment)
            VALUES (:user_id, :secret_hash, :issued_deployment)
            """
        ),
        {
            "user_id": user_id,
            "secret_hash": hash_agent_secret(secret),
            "issued_deployment": _issued_deployment(),
        },
    )


def ensure_bootstrap_owner_agent(engine: Engine) -> None:
    """Install one owner-agent secret for the bootstrap admin, personal mode only.

    A non-example env value is installed once and is not replaced when the env
    value later changes. The published example is never installed. Personal
    mode generates a secret into the owner secret file when it has none.
    Customer mode revokes that example if it was installed earlier and refuses
    to start while the env still holds it.
    """
    raw = os.environ.get(OWNER_AGENT_SECRET)
    example = raw is not None and raw.strip() == OWNER_AGENT_EXAMPLE
    with engine.begin() as db:
        user_id = _bootstrap_user_id(db)
        if user_id is not None:
            _revoke_published_owner_secret(db, user_id)
    if not personal_deployment():
        if example:
            raise RuntimeError(
                "NMR_OWNER_AGENT_SECRET is a committed placeholder and must not be used"
            )
        return
    if user_id is None:
        return
    if raw and raw.strip() and not example:
        message = agent_secret_rule_error(OWNER_AGENT_SECRET, raw)
        if message is not None:
            raise RuntimeError(message)
        secret = raw.strip()
    else:
        secret = _usable_file_secret()
        if secret is None:
            with engine.begin() as db:
                if _active_owner_credential(db, user_id):
                    return
            secret = secrets.token_urlsafe(32)
            _write_owner_secret(secret)
            with engine.begin() as db:
                _install_owner_secret(db, user_id, secret)
            return
        with engine.begin() as db:
            _align_owner_file(db, user_id, secret, owner_secret_file())
        return
    with engine.begin() as db:
        _install_owner_secret(db, user_id, secret)


def rotate_bootstrap_owner_agent(engine: Engine) -> Path:
    """Replace the bootstrap admin's agent secret and write the new file.

    Personal mode only. The previous plaintext stops working.
    """
    if not personal_deployment():
        raise RuntimeError("owner agent rotation is personal mode only")
    secret = secrets.token_urlsafe(32)
    with engine.connect() as db:
        user_id = _bootstrap_user_id(db)
    if user_id is None:
        raise RuntimeError("bootstrap admin is missing")
    path = _write_owner_secret(secret)
    with engine.begin() as db:
        db.execute(
            text(
                """
                UPDATE user_agent_credentials
                SET revoked_at = now()
                WHERE user_id = :user_id AND revoked_at IS NULL
                """
            ),
            {"user_id": user_id},
        )
        _install_owner_secret(db, user_id, secret)
    return path


def user_id_for_agent_secret(db: Connection, secret: str) -> int | None:
    """Active credential for a normal user. Automation users never match."""
    found = active_agent_credential(db, secret)
    if found is None:
        return None
    return found[0]
