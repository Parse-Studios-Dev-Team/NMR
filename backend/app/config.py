"""Environment-backed settings. DATABASE_URL must be postgresql://."""

import logging
import os
from dataclasses import dataclass

from app.committed_secrets import SECRET_KEY_FIXTURES, SECRET_KEY_PLACEHOLDERS, secret_rule_error

logger = logging.getLogger(__name__)


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


@dataclass(frozen=True)
class Settings:
    secret_key: str
    algorithm: str
    access_token_expire_minutes: int
    database_url: str
    migration_database_url: str
    public_registration_enabled: bool
    default_admin_username: str
    default_admin_email: str
    default_admin_password: str | None
    environment: str
    projection_horizon_days: int
    stale_processing_days: int
    app_timezone: str
    nmr_agent_secret: str | None
    nmr_agent_secret_prev: str | None
    nmr_ledger_write_carveout: str
    nmr_floor_write_carveout: str
    nmr_lan_url: str | None
    nmr_lan_host: str | None
    nmr_lan_port: int
    nmr_bind_host: str
    nmr_public_url: str | None
    backup_status_path: str


def openapi_route_options() -> dict[str, str | None]:
    """Interactive docs stay off unless NMR_OPENAPI_ENABLED is set."""
    if _truthy(os.environ.get("NMR_OPENAPI_ENABLED")):
        return {
            "docs_url": "/docs",
            "redoc_url": "/redoc",
            "openapi_url": "/openapi.json",
        }
    return {"docs_url": None, "redoc_url": None, "openapi_url": None}


def _bind_host() -> str:
    raw = (os.environ.get("NMR_BIND_HOST") or "127.0.0.1").strip()
    return raw or "127.0.0.1"


def _secret_key_error(raw: str) -> str | None:
    """None when SECRET_KEY may sign tokens. The message never includes the value."""
    return secret_rule_error(
        "SECRET_KEY",
        raw,
        placeholders=SECRET_KEY_PLACEHOLDERS,
        fixtures=SECRET_KEY_FIXTURES,
    )


def get_settings() -> Settings:
    if os.environ.get("ENVIRONMENT") == "test":
        database_url = (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or "").strip()
    else:
        database_url = (os.environ.get("DATABASE_URL") or "").strip()

    if not database_url.startswith("postgresql://"):
        raise RuntimeError("DATABASE_URL must be a postgresql:// URL")

    secret_key = (os.environ.get("SECRET_KEY") or "").strip()
    secret_key_error = _secret_key_error(os.environ.get("SECRET_KEY") or "")
    if secret_key_error is not None:
        logger.error("%s", secret_key_error)
        raise RuntimeError(secret_key_error)

    return Settings(
        secret_key=secret_key,
        algorithm="HS256",
        access_token_expire_minutes=int(os.environ.get("ACCESS_TOKEN_EXPIRE_MINUTES") or "10080"),
        database_url=database_url,
        migration_database_url=(
            database_url
            if os.environ.get("ENVIRONMENT") == "test"
            else (os.environ.get("MIGRATION_DATABASE_URL") or "").strip() or database_url
        ),
        public_registration_enabled=_truthy(os.environ.get("PUBLIC_REGISTRATION_ENABLED")),
        default_admin_username=os.environ.get("DEFAULT_ADMIN_USERNAME") or "admin",
        default_admin_email=os.environ.get("DEFAULT_ADMIN_EMAIL") or "admin@example.com",
        default_admin_password=os.environ.get("DEFAULT_ADMIN_PASSWORD") or None,
        environment=os.environ.get("ENVIRONMENT") or "development",
        projection_horizon_days=int(os.environ.get("PROJECTION_HORIZON_DAYS") or "30"),
        stale_processing_days=int(os.environ.get("STALE_PROCESSING_DAYS") or "7"),
        app_timezone=os.environ.get("APP_TIMEZONE") or "America/Chicago",
        nmr_agent_secret=os.environ.get("NMR_AGENT_SECRET") or None,
        nmr_agent_secret_prev=os.environ.get("NMR_AGENT_SECRET_PREV") or None,
        nmr_ledger_write_carveout=os.environ.get("NMR_LEDGER_WRITE_CARVEOUT") or "",
        nmr_floor_write_carveout=os.environ.get("NMR_FLOOR_WRITE_CARVEOUT") or "",
        nmr_lan_url=(os.environ.get("NMR_LAN_URL") or "").strip() or None,
        nmr_lan_host=(os.environ.get("NMR_LAN_HOST") or "").strip() or None,
        nmr_lan_port=int(os.environ.get("NMR_LAN_PORT") or "3010"),
        nmr_bind_host=_bind_host(),
        nmr_public_url=(os.environ.get("NMR_PUBLIC_URL") or "").strip() or None,
        backup_status_path=(os.environ.get("NMR_BACKUP_STATUS_PATH") or "backups/status.json").strip(),
    )
