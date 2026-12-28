"""python -m app.rotate_owner_agent

Replaces the bootstrap admin's agent secret in personal mode and writes the
new value to the owner secret file. Prints that file path. Does not print
the secret.

``docker compose exec`` starts as root and would leave a root-owned file.
Drop to appuser before any database or file work. The documented command
does the same:

    docker compose exec -u appuser backend python -m app.rotate_owner_agent
"""

from __future__ import annotations

import os
import sys

from app.auth.agent_credentials import rotate_bootstrap_owner_agent
from app.database import get_engine


def main() -> int:
    if os.geteuid() == 0:
        os.execvp(
            "setpriv",
            [
                "setpriv",
                "--reuid=appuser",
                "--regid=appuser",
                "--init-groups",
                "--inh-caps=-all",
                "--",
                sys.executable,
                "-m",
                "app.rotate_owner_agent",
            ],
        )
    path = rotate_bootstrap_owner_agent(get_engine())
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
