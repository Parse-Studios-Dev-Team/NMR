"""Password hashing stays bcrypt; passlib must read the installed bcrypt version."""

from __future__ import annotations

import bcrypt

from app.auth.password import hash_password, verify_password


def test_bcrypt_version_is_readable_after_password_import() -> None:
    about = getattr(bcrypt, "__about__", None)
    assert about is not None
    version = getattr(about, "__version__", None)
    assert version
    assert str(version).startswith("4.")


def test_hash_and_verify_round_trip_unchanged() -> None:
    hashed = hash_password("AdminPassword123!")
    assert hashed.startswith("$2")
    assert verify_password("AdminPassword123!", hashed) is True
    assert verify_password("wrong-password", hashed) is False
