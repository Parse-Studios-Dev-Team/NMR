"""Copy an encrypted dump into the iCloud Drive folder on this Mac.

A sealed ``.dump.cms`` is already encrypted to the offline key and is copied
as-is. A legacy plaintext ``.dump`` is not age-encrypted. age 1.2.1 has no
hybrid ML-KEM recipient, so that call is refused.
"""

import shutil
from collections.abc import Callable
from pathlib import Path

from nmr_backup.encrypt import encrypt_file
from nmr_backup.seal import SEALED_SUFFIX

EncryptFn = Callable[[Path, Path, str], None]


def replicate_to_icloud(
    *,
    dump_path: Path,
    manifest_path: Path,
    icloud_dir: Path,
    recipient: str,
    encrypt: EncryptFn = encrypt_file,
    copy_sealed: bool = False,
) -> str:
    if dump_path.name.endswith(SEALED_SUFFIX):
        if not (copy_sealed or recipient):
            return "skipped"
        icloud_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dump_path, icloud_dir / dump_path.name)
        shutil.copy2(manifest_path, icloud_dir / manifest_path.name)
        return "ok"
    if not recipient:
        return "skipped"
    icloud_dir.mkdir(parents=True, exist_ok=True)
    encrypted = icloud_dir / f"{dump_path.stem}.dump.age"
    encrypt(dump_path, encrypted, recipient)
    shutil.copy2(manifest_path, icloud_dir / manifest_path.name)
    return "ok"
