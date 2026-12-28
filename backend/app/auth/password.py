"""Password hashing via passlib bcrypt."""

import bcrypt
from passlib.context import CryptContext
from passlib.exc import UnknownHashError

# passlib 1.7.4 reads bcrypt.__about__.__version__. bcrypt 4.1+ dropped
# __about__, which logs a trapped AttributeError on first hash without
# changing the bcrypt digest. Restore the attribute passlib expects.
if not hasattr(bcrypt, "__about__"):
    class _BcryptAbout:
        __version__ = getattr(bcrypt, "__version__", "4.0.0")

    bcrypt.__about__ = _BcryptAbout()

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Not a bcrypt hash. verify_password never succeeds against it.
UNUSABLE_PASSWORD_HASH = "!"


def hash_password(plain_password: str) -> str:
    return pwd_context.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    if not hashed_password or not hashed_password.startswith("$2"):
        return False
    try:
        return bool(pwd_context.verify(plain_password, hashed_password))
    except (UnknownHashError, ValueError):
        return False
