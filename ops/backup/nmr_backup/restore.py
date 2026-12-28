"""pg_restore a custom-format dump into an existing database."""

import subprocess
from pathlib import Path

from nmr_backup.client import pg_restore_command
from nmr_backup.runtime_env import subprocess_env


def restore_database(dump_path: Path, database_url: str) -> None:
    with dump_path.open("rb") as handle:
        completed = subprocess.run(
            pg_restore_command(database_url),
            check=False,
            stdin=handle,
            capture_output=True,
            env=subprocess_env(),
        )
    if completed.returncode not in {0, 1}:
        stderr = completed.stderr.decode("utf-8", errors="replace")
        stdout = completed.stdout.decode("utf-8", errors="replace")
        raise RuntimeError(f"pg_restore failed ({completed.returncode}): {stderr or stdout}")
