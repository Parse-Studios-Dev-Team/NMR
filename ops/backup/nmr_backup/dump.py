"""pg_dump -Fc into an atomically promoted file."""

import subprocess
from pathlib import Path

from nmr_backup.atomic import promote_partial
from nmr_backup.client import pg_dump_command
from nmr_backup.runtime_env import subprocess_env


def dump_database(database_url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    if partial.exists():
        partial.unlink()
    with partial.open("wb") as handle:
        subprocess.run(
            pg_dump_command(database_url),
            check=True,
            stdout=handle,
            env=subprocess_env(),
        )
    promote_partial(partial, dest)
    return dest
