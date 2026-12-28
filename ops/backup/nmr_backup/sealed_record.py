"""Advisory notes the sidecar writes after a seal. The privacy page does not trust this file."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from nmr_backup.atomic import write_json_atomic

SEALED_RECORD_NAME = "sealed.json"


def write_sealed_record(
    backup_root: Path,
    *,
    dump_sha256: str,
    recipient_spki_sha256: str,
    sole_recipient: bool,
    plaintext_was_pgdmp: bool,
    cert_sha256: str,
) -> None:
    payload: dict[str, Any] = {
        "dump_sha256": dump_sha256,
        "recipient_spki_sha256": recipient_spki_sha256,
        "sole_recipient": sole_recipient,
        "plaintext_was_pgdmp": plaintext_was_pgdmp,
        "cert_sha256": cert_sha256,
    }
    write_json_atomic(backup_root / SEALED_RECORD_NAME, payload)
