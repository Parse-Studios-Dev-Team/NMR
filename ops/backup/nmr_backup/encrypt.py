"""age is installed for old images. It is not used to encrypt.

age 1.2.1 recipients are X25519, ssh-ed25519, or ssh-rsa. None of those is a
hybrid ML-KEM wrap, so every age recipient is refused.
"""

from pathlib import Path


class AgeNotInstalledError(RuntimeError):
    pass


class AgeRecipientRefused(RuntimeError):
    """age 1.2.1 cannot wrap a backup with ML-KEM. The call writes nothing."""


def encrypt_file(src: Path, dest: Path, recipient: str) -> None:
    del src, dest, recipient
    raise AgeRecipientRefused(
        "refusing age encryption: age 1.2.1 has no hybrid ML-KEM recipient"
    )
