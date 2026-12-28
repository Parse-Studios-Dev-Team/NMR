"""Fixed binary path and temp directory for the backup sidecar.

``.env`` is mounted as ``env_file``, so it can set ``PATH``, ``TMPDIR``,
``LD_*``, and ``OPENSSL_*``. Those names are ignored here. OpenSSL and
pg_dump are taken from the fixed path, never from ``PATH``.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from pathlib import Path

TRUSTED_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PRIVATE_TMP = Path("/tmp/nmr-backup-private")
_DROPPED = {"PATH", "TMPDIR", "TMP", "TEMP", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"}


class RuntimeEnvError(RuntimeError):
    pass


def ensure_private_tmp() -> Path:
    """A 0700 directory that is not ``TMPDIR`` and is not a symlink."""
    path = PRIVATE_TMP
    if path.is_symlink():
        raise RuntimeEnvError("private tmp is a symlink")
    try:
        path.mkdir(mode=0o700, exist_ok=False)
    except FileExistsError:
        pass
    except OSError as exc:
        raise RuntimeEnvError("private tmp is not available") from exc
    if path.is_symlink() or not path.is_dir():
        raise RuntimeEnvError("private tmp is not a directory")
    info = path.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise RuntimeEnvError("private tmp is not private")
    return path


def _blocked(key: str) -> bool:
    upper = key.upper()
    return (
        upper in _DROPPED
        or upper.startswith("LD_")
        or upper.startswith("DYLD_")
        or upper.startswith("OPENSSL_")
    )


def subprocess_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment for openssl and pg_dump. Drops linker, interpreter, and OpenSSL overrides."""
    source = os.environ if base is None else base
    cleaned: dict[str, str] = {}
    for key, value in source.items():
        if _blocked(key):
            continue
        cleaned[key] = value
    cleaned["PATH"] = TRUSTED_PATH
    cleaned["TMPDIR"] = str(ensure_private_tmp())
    return cleaned


def scrub_process_environment() -> None:
    """Apply the same rules to this process, so later lookups cannot see ``.env``."""
    for key in list(os.environ):
        if _blocked(key):
            os.environ.pop(key, None)
    os.environ["PATH"] = TRUSTED_PATH
    os.environ["TMPDIR"] = str(ensure_private_tmp())


def trusted_executable(name: str) -> str:
    """Absolute path of ``name`` on the fixed path. ``PATH`` is not consulted."""
    for directory in TRUSTED_PATH.split(":"):
        candidate = Path(directory) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    raise RuntimeEnvError(f"{name} is not on the fixed binary path")
