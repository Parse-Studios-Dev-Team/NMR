"""ALGORITHM in the environment cannot select a JWT algorithm."""

import jwt
import pytest

from app.auth.jwt import create_access_token
from app.config import get_settings


def test_algorithm_env_cannot_select_another_jwt_alg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALGORITHM", "none")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-testing-only-minimum-32-chars")
    monkeypatch.setenv("DATABASE_URL", "postgresql://test/nmr_v2_test")
    monkeypatch.setenv("ENVIRONMENT", "test")
    token = create_access_token(1)
    header = jwt.get_unverified_header(token)
    assert header["alg"] == "HS256"
    assert get_settings().algorithm == "HS256"
    jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
