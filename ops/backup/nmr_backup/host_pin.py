"""Check the backup pin on the host, before Docker starts.

Docker Desktop VirtioFS can report a user-owned file as root:root inside the
container. This process uses the host's stat and the hard-coded pin directory.
It does not read an env override for that directory.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from nmr_backup.pin import HOST_PIN_DIR, PinError, verify_host_pin_dir
from nmr_backup.seal import SealError


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Check the backup recipient pin on the host")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--cert", type=Path, default=None)
    args = parser.parse_args(argv)
    cert = args.cert or (args.root / "ops/backup/recipient/recipient.pem")
    try:
        fingerprint = verify_host_pin_dir(cert, HOST_PIN_DIR)
    except (PinError, SealError) as exc:
        reason = getattr(exc, "reason", "seal")
        print(f"backup pin check failed: {reason}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(fingerprint)


if __name__ == "__main__":
    main()
