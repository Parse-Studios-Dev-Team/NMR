"""The env credential fingerprint must not reach egress.log or stderr."""

from __future__ import annotations

import json
import sys

import privacy_gate


class _Client:
    def __init__(self, credential_id: str) -> None:
        self.credential_id = credential_id

    def me(self) -> dict:
        return {"id": 7, "username": "automation", "role": "owner", "is_automation": True}


class _Blocked(Exception):
    def __init__(self) -> None:
        self.kinds: list[str] = []


def test_mask_does_not_write_the_fingerprint_to_the_log_or_stderr(
    tmp_path, capsys, monkeypatch
) -> None:
    fingerprint = "ab" * 16
    seen: dict[str, str] = {}

    class _Egress:
        EgressBlocked = _Blocked

        @staticmethod
        def mask_outbound(job_id, payload, **kwargs):
            del kwargs
            seen["job"] = job_id
            log = tmp_path / "egress.log"
            log.write_text(json.dumps({"job": job_id}) + "\n")
            print(f"AI egress blocked for job {job_id}", file=sys.stderr)
            return payload

    monkeypatch.setattr(privacy_gate, "egress", lambda: _Egress)
    monkeypatch.setattr(privacy_gate, "privacy_root", lambda: tmp_path)
    monkeypatch.setattr(privacy_gate, "_load_key", lambda: None)
    privacy_gate.bind_client(_Client(fingerprint))
    try:
        privacy_gate.mask_result({"status": "ok"}, "mcp:read")
    finally:
        privacy_gate.bind_client(None)
    logged = (tmp_path / "egress.log").read_text()
    captured = capsys.readouterr()
    assert fingerprint not in seen["job"]
    assert fingerprint not in logged
    assert fingerprint not in captured.err
    assert "cid:" + fingerprint not in logged
    assert "cid:" + fingerprint not in captured.err
