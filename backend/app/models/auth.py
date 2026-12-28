"""Auth request/response models. Invite-only: public register is gated in the router."""

from pydantic import BaseModel, Field, field_validator

from app.auth.roles import Role

MIN_PASSWORD_LENGTH = 12
PASSWORD_TOO_SHORT = f"password must be at least {MIN_PASSWORD_LENGTH} characters"


def _require_password(value: str) -> str:
    if len(value.strip()) < MIN_PASSWORD_LENGTH:
        raise ValueError(PASSWORD_TOO_SHORT)
    return value


class UserRegister(BaseModel):
    username: str
    email: str
    password: str
    role: Role = "viewer"


class UserLogin(BaseModel):
    username: str
    password: str


class UserCreate(BaseModel):
    username: str
    email: str
    password: str
    role: Role = "viewer"
    account_ids: list[int] = Field(default_factory=list)
    # False keeps create and delete together. True refuses ledger deletes only.
    deny_ledger_delete: bool = False

    @field_validator("password")
    @classmethod
    def password_meets_minimum(cls, value: str) -> str:
        return _require_password(value)


class UserPatch(BaseModel):
    email: str | None = None
    role: Role | None = None
    is_active: bool | None = None
    password: str | None = None
    account_ids: list[int] | None = None
    deny_ledger_delete: bool | None = None

    @field_validator("password")
    @classmethod
    def password_meets_minimum(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _require_password(value)


class UserResponse(BaseModel):
    id: int
    username: str
    email: str
    role: str
    is_active: bool
    is_automation: bool = False
    created_at: str


class AdminUserResponse(UserResponse):
    account_ids: list[int] = Field(default_factory=list)
    # T14: links an owner still has to approve; not in account_ids until then.
    pending_access_grants: list[dict[str, int]] = Field(default_factory=list)
    deny_ledger_delete: bool = False


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class AgentCredentialIssued(BaseModel):
    user_id: int
    agent_secret: str


class AgentCredentialRevoked(BaseModel):
    user_id: int
    revoked: bool
