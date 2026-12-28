"""Sourced privacy facts. Status means whether that protection holds."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import random
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

import jsonschema
import pytest
import server
from fastapi.testclient import TestClient

from app.domain import cms_verify
from app.domain import privacy as privacy_mod
from app.domain.lan import assess_public_internet
from app.domain.cms_verify import certificate_ski, dump_matches_pinned_cert
from app.domain.privacy import PrivacyInputs, build_privacy_status, privacy_status_from_settings
from tools import privacy_status

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops" / "backup"))
from nmr_backup.hybrid import install_test_recipient_kem  # noqa: E402
from nmr_backup.seal import dump_and_seal as _dump_and_seal, load_recipient  # noqa: E402


def dump_and_seal(*args, **kwargs):
    recipient = kwargs.get("recipient", args[2] if len(args) > 2 else None)
    if recipient is not None:
        install_test_recipient_kem(recipient.path)
    return _dump_and_seal(*args, **kwargs)


def _der_len(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    raw = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _with_pinned_cert(cms: bytes, der: bytes) -> bytes:
    """Same originator insertion the sidecar uses, so the header carries the cert."""
    certs = bytes([0xA0]) + _der_len(len(der)) + der
    origin = bytes([0xA0]) + _der_len(len(certs)) + certs
    marker = bytes.fromhex("3080020100")
    idx = cms.find(marker)
    assert 0 <= idx <= 64
    at = idx + len(marker)
    return cms[:at] + origin + cms[at:]
TOPICS = (
    "login and auth",
    "network exposure",
    "encryption in transit",
    "database at rest",
    "backups",
    "staff access to raw data",
    "AI providers",
    "deletion and retention",
)
STATUSES = {"yes", "no", "partial", "unknown"}
FORBIDDEN = ("masked before any AI", "fully encrypted", "insured")
_SECRET = "test-secret-key-for-testing-only-minimum-32-chars"
# Not a committed fixture: the page subprocess is not the pytest process.
_PAGE_SECRET = "round12-page-subprocess-secret-not-a-fixture"
_DATABASE = "postgresql://postgres:test-only-password@127.0.0.1:5433/nmr_v2_test"


def _inputs(**overrides: object) -> PrivacyInputs:
    base: dict[str, object] = {
        "bind_host": "127.0.0.1",
        "public_url": None,
        "lan_url": None,
        "public_registration_enabled": False,
        "backup_age_recipient_set": False,
        "rag_generate_off": True,
        "embedding_provider": "hash",
        "embedding_note": None,
        "ollama_host": "127.0.0.1",
    }
    base.update(overrides)
    return PrivacyInputs(**base)  # type: ignore[arg-type]


def _facts(**overrides: object) -> dict[str, dict[str, str]]:
    body = build_privacy_status(_inputs(**overrides))
    return {fact["topic"]: fact for fact in body["facts"]}


def _auth(client: TestClient) -> dict[str, str]:
    login = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_plain_summary_is_short_and_does_not_claim_masking_before_ai() -> None:
    body = build_privacy_status(_inputs())
    summary = body["plain_summary"]
    assert isinstance(summary, str)
    sentences = [part.strip() for part in summary.split(".") if part.strip()]
    assert len(sentences) >= 4
    lowered = summary.lower()
    assert "masked" not in lowered
    assert "raw" in lowered
    assert "agent" in lowered
    blob = json.dumps(body).lower()
    for phrase in FORBIDDEN:
        assert phrase.lower() not in blob


def test_facts_have_topic_status_statement_and_source() -> None:
    body = build_privacy_status(_inputs())
    assert [fact["topic"] for fact in body["facts"]] == list(TOPICS)
    assert body["public_internet_check"] == "best-effort"
    assert body["status_means"].startswith("yes means the protection holds")
    for fact in body["facts"]:
        assert set(fact) == {"topic", "status", "statement", "source"}
        assert fact["status"] in STATUSES
        assert fact["statement"].strip()
        assert fact["source"].strip()
        assert "config:" in fact["source"] or "code:" in fact["source"] or "docs:" in fact["source"]


def test_no_fact_contains_forbidden_overclaims() -> None:
    bodies = [
        build_privacy_status(_inputs()),
        build_privacy_status(
            _inputs(
                bind_host="0.0.0.0",
                public_url="https://books.example.com",
                lan_url="http://10.0.0.42:3010",
                public_registration_enabled=True,
                backup_age_recipient_set=True,
                rag_generate_off=False,
                embedding_provider="remote",
                ollama_host="127.0.0.1",
            )
        ),
        build_privacy_status(
            _inputs(embedding_provider=None, embedding_note="could not be read")
        ),
    ]
    for body in bodies:
        blob = json.dumps(body).lower()
        for phrase in FORBIDDEN:
            assert phrase.lower() not in blob
        assert "insurance" not in blob


def test_states_current_gaps_in_plain_english() -> None:
    facts = _facts()
    transit = facts["encryption in transit"]
    assert transit["status"] == "no"
    assert "LAN traffic is not TLS-encrypted unless configured" in transit["statement"]
    assert "code:backend/app/domain/lan.py" in transit["source"]

    database = facts["database at rest"]
    assert database["status"] == "no"
    assert "not encrypted at rest by this software" in database["statement"]
    assert "unknown" in database["statement"].lower()
    assert "docs:docs/ops/database-and-backups.md" in database["source"]

    backups = facts["backups"]
    assert backups["status"] == "unknown"
    assert "No backup dumps yet" in backups["statement"]
    assert "12 weeks" in backups["statement"]
    assert "docs:docs/ops/database-and-backups.md" in backups["source"]

    ai = facts["AI providers"]
    assert ai["status"] == "no"
    assert "model provider sees raw tool outputs" in ai["statement"]
    assert "code:mcp-server/src/tools.py" in ai["source"]

    deletion = facts["deletion and retention"]
    assert deletion["status"] == "partial"
    assert "12 weeks" in deletion["statement"]
    assert "code:backend/app/routers/accounts.py" in deletion["source"]


def test_backup_wording_matches_ops_sources() -> None:
    doc = (ROOT / "docs/ops/database-and-backups.md").read_text()
    retention = (ROOT / "ops/backup/nmr_backup/retention.py").read_text()
    replica = (ROOT / "ops/backup/nmr_backup/replica.py").read_text()
    seal = (ROOT / "ops/backup/nmr_backup/seal.py").read_text()
    pipeline = (ROOT / "ops/backup/nmr_backup/pipeline.py").read_text()
    assert "No plaintext dump is written" in doc
    assert "12 weeks" in doc
    assert "weekly_weeks: int = 12" in retention
    assert "if not recipient" in replica
    assert '"-aes-256-gcm"' in seal and '"rsa_oaep_md:sha256"' in seal
    assert "refusing to write a plaintext dump" in pipeline
    backups = _facts()["backups"]
    assert "No backup dumps yet" in backups["statement"]
    assert "12 weeks" in backups["statement"]
    assert "code:ops/backup/nmr_backup/retention.py" in backups["source"]
    sealed = _facts(backup_local_sealed=True)["backups"]
    assert "code:ops/backup/nmr_backup/seal.py" in sealed["source"]


def test_sealed_backups_without_legacy_dumps_say_yes() -> None:
    body = build_privacy_status(_inputs(backup_local_sealed=True))
    backups = {fact["topic"]: fact for fact in body["facts"]}["backups"]
    assert backups["status"] == "yes"
    assert "not kept on this computer" in backups["statement"]
    assert "unencrypted dump is saved" in backups["statement"]
    assert "12 weeks" in backups["statement"]
    assert "not kept on this computer" in body["plain_summary"]


def test_sealed_backups_with_legacy_dumps_stay_partial_and_count_them() -> None:
    body = build_privacy_status(_inputs(backup_local_sealed=True, legacy_plaintext_dumps=42))
    backups = {fact["topic"]: fact for fact in body["facts"]}["backups"]
    assert backups["status"] == "partial"
    assert "42 older local backup dumps" in backups["statement"]
    assert "unencrypted" in backups["statement"]
    assert "Older copies made before that are not encrypted" in body["plain_summary"]


def test_sealing_is_read_from_the_sidecar_status_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    status = tmp_path / "status.json"
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(status))

    def backups() -> dict[str, str]:
        return {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]

    assert backups()["status"] == "unknown"  # no status file is not evidence of encryption
    assert "No backup dumps yet" in backups()["statement"]
    status.write_text(json.dumps({"local_encryption": "none"}))
    assert backups()["status"] == "unknown"
    status.write_text("{not json")
    assert backups()["status"] == "unknown"
    # A forged or carried-forward status is not evidence of a sealed dump.
    status.write_text(json.dumps({
        "local_encryption": "cms-authenveloped/rsaes-oaep-sha256/aes-256-gcm",
        "legacy_plaintext_dumps": 3,
    }))
    assert backups()["status"] == "unknown"
    local = tmp_path / "local"
    local.mkdir()
    header = (
        b"\x30\x80"
        + bytes.fromhex("060b2a864886f70d0109100117")
        + bytes.fromhex("06092a864886f70d010107")
        + bytes.fromhex("0609608648016503040201")
        + bytes.fromhex("060960864801650304012e")
    )
    sealed = local / "20261202T000000Z.dump.cms"
    sealed.write_bytes(header + b"PGDMP-not-a-seal")
    assert backups()["status"] == "unknown"  # a header plus a plaintext body is not sealed
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-keys"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=privacy-test-only"],
        check=True, capture_output=True,
    )
    plain = outside / "plain.bin"
    plain.write_bytes(b"PGDMP synthetic privacy bytes")
    subprocess.run(
        [openssl, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(cert),
         "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256", "-aes-256-gcm",
         "-in", str(plain), "-out", str(sealed)],
        check=True, capture_output=True,
    )
    der = subprocess.run([openssl, "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True).stdout
    sealed.write_bytes(_with_pinned_cert(sealed.read_bytes(), der))
    pin = outside / "pin"
    pin.write_text(hashlib.sha256(der).hexdigest() + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    (tmp_path / "pin-state.json").write_text(
        json.dumps({"pin_reason": None, "consecutive_failures": 0}), encoding="utf-8"
    )
    other_key = outside / "other.pem"
    other_cert = outside / "other-cert.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(other_key), "-out", str(other_cert),
         "-days", "90", "-subj", "/CN=privacy-attacker"],
        check=True, capture_output=True,
    )
    attacker = local / "20261202T010000Z.dump.cms"
    subprocess.run(
        [openssl, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(other_cert),
         "-aes-256-gcm", "-in", str(plain), "-out", str(attacker)],
        check=True, capture_output=True,
    )
    assert backups()["status"] == "unknown"  # latest dump is the attacker's certificate
    attacker.unlink()
    nested = tmp_path / "staging" / "notes.sql"
    nested.parent.mkdir()
    nested.write_text("--\n-- PostgreSQL database dump\n", encoding="utf-8")
    exported = tmp_path / "exports" / "ledger.backup"
    exported.parent.mkdir()
    exported.write_bytes(b"\x1f\x8b" + b"PGDMP gzipped leftover")
    raw = tmp_path / "copies" / "nightly"
    raw.parent.mkdir()
    raw.write_bytes(b"PGDMP synthetic leftover")
    assert backups()["status"] == "partial"
    assert "3 older local backup dumps" in backups()["statement"]
    nested.unlink()
    exported.unlink()
    raw.unlink()
    # The status object is not the sidecar schema, so it is unclassified.
    assert backups()["status"] == "partial"
    assert "3 older" not in backups()["statement"]
    assert "could not be classified" in backups()["statement"]
    sealed.write_bytes(sealed.read_bytes() + b"PGDMP-trailing")
    assert backups()["status"] == "unknown"
    sealed.write_bytes(_with_pinned_cert(subprocess.run(
        [openssl, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(cert),
         "-aes-256-gcm", "-in", str(plain)],
        check=True, capture_output=True,
    ).stdout, der))
    status.write_text(json.dumps({"pin_reason": "pin_mismatch", "local_encryption": "cms-authenveloped/rsaes-oaep-sha256/aes-256-gcm"}))
    assert backups()["status"] == "unknown"


def _use_root_pin(monkeypatch: pytest.MonkeyPatch, pin: Path, cert: Path) -> None:
    """Point the checker at a temp pin. Production paths stay hard-coded."""
    monkeypatch.setattr(privacy_mod, "_PIN_PATHS", (pin,))
    monkeypatch.setattr(privacy_mod, "_CERT_PATHS", (cert,))
    monkeypatch.setattr(privacy_mod, "pin_owner_uid", lambda _path: 0)


def _trust_record(root: Path, dump: Path, *, pin: str = "ab" * 32, sole: bool = True, pgdmp: bool = True) -> None:
    record = {
        "dump_sha256": hashlib.sha256(dump.read_bytes()).hexdigest(),
        "recipient_spki_sha256": pin,
        "pin_sha256": pin,
        "sole_recipient": sole,
        "plaintext_was_pgdmp": pgdmp,
        "cert_sha256": pin,
    }
    (root / "sealed.json").write_text(json.dumps(record), encoding="utf-8")


def test_forged_record_and_attacker_cms_are_not_sealed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-66: sealed.json cannot make a plaintext dump or an attacker CMS look sealed."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    status = tmp_path / "status.json"
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(status))
    status.write_text(json.dumps({"schema": "nmr.backup.status.v1"}), encoding="utf-8")

    def backups() -> dict[str, str]:
        return {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]

    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-ad66"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=ad66-pin"],
        check=True, capture_output=True,
    )
    der = subprocess.run(
        [openssl, "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True
    ).stdout
    pin = outside / "pin"
    pin.write_text(hashlib.sha256(der).hexdigest() + "\n", encoding="utf-8")
    # An env path is not the pin, even when it names this file.
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_CERT", str(cert))
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_PIN_PATH", str(pin))
    dump = tmp_path / "local" / "20261202T000000Z.dump.cms"
    dump.parent.mkdir()
    plain = b"PGDMP synthetic renamed dump"
    subprocess.run(
        [openssl, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(cert),
         "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256", "-aes-256-gcm",
         "-in", "/dev/stdin", "-out", str(dump)],
        input=plain, check=True, capture_output=True,
    )
    dump.write_bytes(_with_pinned_cert(dump.read_bytes(), der))
    _trust_record(tmp_path, dump)
    assert backups()["status"] == "unknown"  # pin file is not visible; the JSON is not the pin
    _use_root_pin(monkeypatch, pin, cert)
    (tmp_path / "pin-state.json").write_text(
        json.dumps({"pin_reason": None, "consecutive_failures": 0}), encoding="utf-8"
    )
    assert backups()["status"] == "yes"
    dump.write_bytes(plain)
    _trust_record(tmp_path, dump)
    assert backups()["status"] == "no"  # renamed plaintext plus a forged record
    assert "Local backup dumps are unencrypted" in backups()["statement"]
    other_key = outside / "other.pem"
    other_cert = outside / "other-cert.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(other_key), "-out", str(other_cert),
         "-days", "90", "-subj", "/CN=ad66-attacker"],
        check=True, capture_output=True,
    )
    subprocess.run(
        [openssl, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(other_cert),
         "-aes-256-gcm", "-in", "/dev/stdin", "-out", str(dump)],
        input=plain, check=True, capture_output=True,
    )
    _trust_record(tmp_path, dump)
    assert backups()["status"] == "unknown"  # CMS for a different certificate
    dump.write_bytes(_with_pinned_cert(subprocess.run(
        [openssl, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(cert),
         "-aes-256-gcm", "-in", "/dev/stdin"],
        input=plain, check=True, capture_output=True,
    ).stdout, der))
    pin.unlink()
    assert backups()["status"] == "unknown"  # missing pin fails closed


def test_forged_der_gzip_sql_and_pin_state_are_not_sealed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-54: a spanning indefinite DER that holds the cert and plaintext is not sealed."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    status = tmp_path / "status.json"
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(status))
    status.write_text("{}\n", encoding="utf-8")

    def backups() -> dict[str, str]:
        return {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]

    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-forge"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=forge"],
        check=True, capture_output=True,
    )
    der = subprocess.run(
        [openssl, "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True
    ).stdout
    pin = outside / "pin"
    pin.write_text(hashlib.sha256(der).hexdigest() + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    local = tmp_path / "local"
    local.mkdir()
    payload = b"PGDMP-forged\nCREATE TABLE ledger(id int);\nINSERT INTO ledger VALUES (1);\n"
    oid = bytes.fromhex("060b2a864886f70d0109100117")
    body = oid + der + bytes([0x04]) + _der_len(len(payload)) + payload
    forged = local / "20261202T020000Z.dump.cms"
    forged.write_bytes(bytes([0x30, 0x80]) + body + bytes([0x00, 0x00]))
    assert backups()["status"] == "unknown"
    (tmp_path / "exports").mkdir()
    (tmp_path / "exports" / "nightly.dump.gz").write_bytes(b"\x1f\x8bfake")
    (tmp_path / "exports" / "ledger.sql.gz").write_bytes(b"\x1f\x8bnot-sql")
    (tmp_path / "exports" / "plain.txt").write_text("--\n-- PostgreSQL database dump\n", encoding="utf-8")
    plain = outside / "plain.bin"
    plain.write_bytes(b"PGDMP synthetic")
    real = local / "20261202T030000Z.dump.cms"
    subprocess.run(
        [openssl, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(cert),
         "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256", "-aes-256-gcm",
         "-in", str(plain), "-out", str(real)],
        check=True, capture_output=True,
    )
    real.write_bytes(_with_pinned_cert(real.read_bytes(), der))
    forged.unlink()
    (tmp_path / "pin-state.json").write_text(
        json.dumps({"pin_reason": None, "consecutive_failures": 0}), encoding="utf-8"
    )
    assert backups()["status"] == "partial"
    assert "3 older local backup dumps" in backups()["statement"]
    (tmp_path / "pin-state.json").write_text(json.dumps({"pin_reason": "pin_mismatch"}), encoding="utf-8")
    status.unlink()
    assert backups()["status"] == "unknown"


def test_deletion_fact_matches_routers() -> None:
    accounts = (ROOT / "backend/app/routers/accounts.py").read_text()
    ledger = (ROOT / "backend/app/routers/ledger.py").read_text()
    assert "@router.delete" not in accounts
    assert "@router.delete" in ledger
    deletion = _facts()["deletion and retention"]
    assert "no endpoint that deletes a client" in deletion["statement"]
    assert "ledger rows can be deleted" in deletion["statement"]


def test_staff_access_states_admin_link_and_database_operator() -> None:
    staff = _facts()["staff access to raw data"]
    assert staff["status"] == "partial"
    assert "403" in staff["statement"]
    assert "admin" in staff["statement"].lower()
    assert "Postgres" in staff["statement"]
    assert "code:backend/app/utils/account_access.py" in staff["source"]
    assert "code:backend/app/routers/admin.py" in staff["source"]


def test_registration_flag_does_not_claim_open_signup() -> None:
    login = _facts(public_registration_enabled=True)["login and auth"]
    assert login["status"] == "yes"
    assert "refuses every request" in login["statement"]
    assert "PUBLIC_REGISTRATION_ENABLED is on" in login["statement"]
    assert "code:backend/app/routers/auth.py" in login["source"]


def test_public_internet_reflects_bind_and_configured_url() -> None:
    loopback = assess_public_internet(bind_host="127.0.0.1", urls=[None, None])
    assert loopback.exposed is False
    assert loopback.check == "best-effort"
    assert loopback.basis.startswith("best-effort:")

    lan = assess_public_internet(
        bind_host="0.0.0.0",
        urls=["http://10.0.0.42:3010", None],
    )
    assert lan.exposed is False
    assert lan.check == "best-effort"

    public_url = assess_public_internet(
        bind_host="127.0.0.1",
        urls=["https://books.example.com", None],
    )
    assert public_url.exposed is True
    assert "books.example.com" in public_url.basis
    assert "supersecret" not in public_url.basis

    public_bind = assess_public_internet(bind_host="8.8.8.8", urls=[None, None])
    assert public_bind.exposed is True

    private_bind = assess_public_internet(bind_host="10.0.0.9", urls=[None, None])
    assert private_bind.exposed is False


def test_public_url_userinfo_is_not_echoed() -> None:
    body = build_privacy_status(
        _inputs(public_url="https://user:supersecret@books.example.com")
    )
    assert body["public_internet"] is True
    assert "supersecret" not in json.dumps(body)
    assert "books.example.com" in body["public_internet_basis"]


def test_https_url_is_partial_transit_not_a_full_claim() -> None:
    facts = _facts(public_url="https://books.example.com")
    transit = facts["encryption in transit"]
    assert transit["status"] == "partial"
    assert "https" in transit["statement"]
    assert "does not terminate TLS" in transit["statement"]
    network = facts["network exposure"]
    assert network["status"] == "no"


def test_lan_bind_is_partial_network_exposure() -> None:
    body = build_privacy_status(_inputs(bind_host="0.0.0.0", lan_url="http://10.0.0.8:3010"))
    assert body["public_internet"] is False
    network = {fact["topic"]: fact for fact in body["facts"]}["network exposure"]
    assert network["status"] == "partial"
    assert "all interfaces" in network["statement"]


def test_unknown_embedding_provider_is_not_invented() -> None:
    ai = _facts(embedding_provider=None, embedding_note="could not be read")["AI providers"]
    assert "unknown" in ai["statement"].lower()
    assert "hash" not in ai["statement"].lower()
    assert "model provider sees raw tool outputs" in ai["statement"]


def test_backup_recipient_set_with_no_dumps_does_not_say_unencrypted() -> None:
    backups = _facts(backup_age_recipient_set=True)["backups"]
    assert backups["status"] == "unknown"
    assert "No backup dumps yet" in backups["statement"]
    assert "local backup dumps are unencrypted" not in backups["statement"].lower()
    assert "12 weeks" in backups["statement"]
    present = _facts(backup_age_recipient_set=True, legacy_plaintext_dumps=2)["backups"]
    assert present["status"] == "partial"
    assert "local backup dumps are unencrypted" in present["statement"].lower()
    assert "age-encrypted" in present["statement"]


def test_privacy_status_from_settings_hides_recipient_value(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "missing-status.json"))
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_PUBLIC_URL", raising=False)
    monkeypatch.delenv("NMR_LAN_URL", raising=False)
    monkeypatch.setenv("NMR_BACKUP_AGE_RECIPIENT", "age1FAKEKEYnotreal")
    monkeypatch.setenv("NMR_RAG_GENERATE", "off")
    monkeypatch.delenv("NMR_EMBEDDING_PROVIDER", raising=False)
    monkeypatch.delenv("NMR_EMBEDDING_URL", raising=False)
    body = privacy_status_from_settings()
    assert "age1FAKEKEYnotreal" not in json.dumps(body)
    backups = {fact["topic"]: fact for fact in body["facts"]}["backups"]
    assert backups["status"] == "unknown"
    assert "No backup dumps yet" in backups["statement"]
    assert "local backup dumps are unencrypted" not in backups["statement"].lower()
    assert body["public_internet"] is False
    assert body["public_internet_check"] == "best-effort"


@pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") or "").startswith("postgresql://"),
    reason="TEST_DATABASE_URL must be a postgresql:// URL",
)
def test_privacy_endpoint_requires_auth_and_reflects_public_url(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_PUBLIC_URL", raising=False)
    monkeypatch.delenv("NMR_LAN_URL", raising=False)
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    assert client.get("/api/privacy/status").status_code == 401

    headers = _auth(client)
    closed = client.get("/api/privacy/status", headers=headers)
    assert closed.status_code == 200, closed.text
    assert closed.json()["public_internet"] is False
    assert closed.json()["public_internet_check"] == "best-effort"

    monkeypatch.setenv("NMR_PUBLIC_URL", "https://books.example.com")
    opened = client.get("/api/privacy/status", headers=headers)
    assert opened.status_code == 200, opened.text
    assert opened.json()["public_internet"] is True
    connection = client.get("/api/connection", headers=headers)
    assert connection.status_code == 200, connection.text
    assert connection.json()["public_internet"] is True
    assert connection.json()["public_internet_check"] == "best-effort"
    blob = json.dumps({"privacy": opened.json(), "connection": connection.json()}).lower()
    for phrase in FORBIDDEN:
        assert phrase.lower() not in blob


def _pin_state_ok(root: Path) -> None:
    (root / "pin-state.json").write_text(
        json.dumps({"pin_reason": None, "consecutive_failures": 0}), encoding="utf-8"
    )


def _enveloped(openssl: str, cert: Path, dest: Path, plain: bytes) -> None:
    subprocess.run(
        [openssl, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(cert),
         "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256", "-aes-256-gcm",
         "-in", "/dev/stdin", "-out", str(dest)],
        input=plain, check=True, capture_output=True,
    )


def test_unreadable_pin_says_cannot_verify_and_still_counts_plaintext(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-68: an unreadable pin is not 'unencrypted' or 'sealed', and the count still shows."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "notes.cms").write_bytes(b"PGDMP synthetic renamed dump")
    (tmp_path / "exports").mkdir()
    (tmp_path / "exports" / "evil.json").write_bytes(b"\x1f\x8bnot-a-manifest")

    def backups() -> dict[str, str]:
        body = privacy_status_from_settings()
        return {fact["topic"]: fact for fact in body["facts"]}["backups"] | {
            "plain_summary": body["plain_summary"]
        }

    fact = backups()
    assert "Sealed status cannot be verified from this container" in fact["statement"]
    assert "unencrypted" not in fact["statement"].lower()
    assert "New backup dumps are encrypted" not in fact["statement"]
    assert "2 plaintext backup dumps" in fact["statement"]
    assert "unencrypted" not in fact["plain_summary"].lower()
    assert fact["status"] == "unknown"


def test_plaintext_cms_and_json_names_count_and_bad_pin_state_is_not_clean(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-54: content classifies dumps, and a missing or forged pin-state is not a clean page."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    status = tmp_path / "status.json"
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(status))
    status.write_text("{}\n", encoding="utf-8")
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-ad54"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=ad54"],
        check=True, capture_output=True,
    )
    der = subprocess.run(
        [openssl, "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True
    ).stdout
    pin = outside / "pin"
    pin.write_text(hashlib.sha256(der).hexdigest() + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    local = tmp_path / "local"
    local.mkdir()
    sealed = local / "20261202T000000Z.dump.cms"
    _enveloped(openssl, cert, sealed, b"PGDMP synthetic")
    sealed.write_bytes(_with_pinned_cert(sealed.read_bytes(), der))
    _pin_state_ok(tmp_path)
    (local / "hidden.cms").write_bytes(b"PGDMP under a cms name")
    (tmp_path / "hidden.json").write_bytes(b"\x1f\x8bgzip-named-json")

    def backups() -> dict[str, str]:
        return {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]

    assert backups()["status"] == "partial"
    assert "2 older local backup dumps" in backups()["statement"]
    (tmp_path / "pin-state.json").unlink()
    assert "Sealed status cannot be verified from this container" in backups()["statement"]
    assert backups()["status"] != "yes"
    assert "unencrypted" not in backups()["statement"].lower()
    (tmp_path / "pin-state.json").write_text("{not-json", encoding="utf-8")
    assert "Sealed status cannot be verified from this container" in backups()["statement"]
    assert "New backup dumps are encrypted" not in backups()["statement"]


def test_auth_enveloped_and_originator_cert_are_not_sealed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-70: a real AES-GCM dump for the pinned cert is sealed; originatorInfo is not."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text(
        json.dumps({"schema": "nmr.backup.status.v1"}), encoding="utf-8"
    )
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-ad67"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=ad67-pin"],
        check=True, capture_output=True,
    )
    der = subprocess.run(
        [openssl, "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True
    ).stdout
    pin = outside / "pin"
    pin.write_text(hashlib.sha256(der).hexdigest() + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    _pin_state_ok(tmp_path)
    local = tmp_path / "local"
    local.mkdir()
    dump = local / "20261202T000000Z.dump.cms"
    subprocess.run(
        [openssl, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(cert),
         "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256", "-aes-256-gcm",
         "-in", "/dev/stdin", "-out", str(dump)],
        input=b"PGDMP synthetic", check=True, capture_output=True,
    )
    dump.write_bytes(_with_pinned_cert(dump.read_bytes(), der))

    def backups() -> dict[str, str]:
        return {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]

    assert backups()["status"] == "yes"
    assert "New backup dumps are encrypted" in backups()["statement"]
    other_key = outside / "other.pem"
    other_cert = outside / "other.pem.crt"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(other_key),
         "-out", str(other_cert), "-days", "90", "-subj", "/CN=ad67-other"],
        check=True, capture_output=True,
    )
    _enveloped(openssl, other_cert, dump, b"PGDMP synthetic")
    dump.write_bytes(_with_pinned_cert(dump.read_bytes(), der))
    assert backups()["status"] == "unknown"
    assert "New backup dumps are encrypted" not in backups()["statement"]
    assert "Sealed status cannot be verified from this container" in backups()["statement"]


def test_symlink_pin_is_not_followed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """AD-69: the pin open uses O_NOFOLLOW, so a symlink is not the root pin."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text("{}\n", encoding="utf-8")
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-ad69"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=ad69"],
        check=True, capture_output=True,
    )
    der = subprocess.run(
        [openssl, "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True
    ).stdout
    target = outside / "real-pin"
    target.write_text(hashlib.sha256(der).hexdigest() + "\n", encoding="utf-8")
    link = outside / "pin-link"
    link.symlink_to(target)
    _use_root_pin(monkeypatch, link, cert)
    _pin_state_ok(tmp_path)
    local = tmp_path / "local"
    local.mkdir()
    _enveloped(openssl, cert, local / "20261202T000000Z.dump.cms", b"PGDMP synthetic")

    backups = {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]
    assert "Sealed status cannot be verified from this container" in backups["statement"]
    assert backups["status"] != "yes"


def test_sidecar_enveloped_dump_with_a_readable_pin_is_sealed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A dump the sidecar writes is id-envelopedData, so a matching pin says sealed."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text(
        json.dumps({"schema": "nmr.backup.status.v1"}), encoding="utf-8"
    )
    outside = tmp_path.parent / f"{tmp_path.name}-sidecar"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    openssl = shutil.which("openssl")
    assert openssl
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=sidecar-seal"],
        check=True, capture_output=True,
    )
    recipient = load_recipient(cert)
    pin = outside / "pin"
    pin.write_text(recipient.sha256 + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    _pin_state_ok(tmp_path)
    local = tmp_path / "local"
    payload = outside / "plain.bin"
    payload.write_bytes(b"PGDMP synthetic sidecar bytes")
    dest = local / "20261202T000000Z.dump.cms"
    dump_and_seal(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())", str(payload)],
        dest,
        recipient,
    )
    raw = dest.read_bytes()
    assert raw.startswith(b"NMHB\x01")
    assert b"PGDMP" not in raw[:16]
    backups = {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]
    assert backups["status"] == "yes"
    assert "New backup dumps are encrypted" in backups["statement"]
    assert "cannot be verified" not in backups["statement"]
    assert "no unencrypted dump is saved" in backups["statement"]


def test_hand_built_auth_enveloped_shell_around_gzip_is_not_sealed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-67: a forged AuthEnvelopedData shell around gzip is not a seal."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text("{}\n", encoding="utf-8")
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-shell"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=auth-shell"],
        check=True, capture_output=True,
    )
    der = subprocess.run(
        [openssl, "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True
    ).stdout
    pin = outside / "pin"
    pin.write_text(hashlib.sha256(der).hexdigest() + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    _pin_state_ok(tmp_path)
    gzipped = b"\x1f\x8b" + b"plaintext-gzip-body"
    oid = bytes.fromhex("060b2a864886f70d0109100117")
    body = oid + der + bytes([0x04]) + _der_len(len(gzipped)) + gzipped
    shell = bytes([0x30, 0x80]) + body + bytes([0x00, 0x00])
    local = tmp_path / "local"
    local.mkdir()
    (local / "20261202T000000Z.dump.cms").write_bytes(shell)
    backups = {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]
    assert backups["status"] != "yes"
    assert "New backup dumps are encrypted" not in backups["statement"]


def test_mcp_privacy_tool_passes_through_http_body() -> None:
    class _Client:
        def privacy_status(self) -> dict[str, object]:
            return {
                "facts": [{"topic": "login and auth", "status": "yes", "statement": "Sign-in is required.", "source": "code:backend/app/routers/auth.py"}],
                "public_internet": False,
                "public_internet_check": "best-effort",
            }

    assert privacy_status(_Client())["public_internet_check"] == "best-effort"


def test_mcp_privacy_status_schema_is_complete() -> None:
    tool = next(item for item in server.tool_definitions() if item.name == "privacy_status")
    incoming = tool.inputSchema
    assert incoming["type"] == "object"
    assert incoming["properties"] == {}
    assert incoming["additionalProperties"] is False
    assert incoming.get("description")

    outgoing = tool.outputSchema
    assert outgoing is not None
    assert [branch["type"] for branch in outgoing["oneOf"]] == ["object", "object"]
    owner = next(
        branch for branch in outgoing["oneOf"]
        if branch["properties"]["public_internet_check"].get("const") == "best-effort"
    )
    assert owner["additionalProperties"] is False
    for key in (
        "facts",
        "public_internet",
        "public_internet_check",
        "public_internet_basis",
        "status_means",
        "plain_summary",
    ):
        assert key in owner["properties"]
        assert key in owner["required"]
    assert owner["properties"]["plain_summary"]["type"] == "string"
    fact = owner["properties"]["facts"]["items"]
    assert fact["additionalProperties"] is False
    assert fact["required"] == ["topic", "status", "statement", "source"]
    assert fact["properties"]["status"]["enum"] == ["yes", "no", "partial", "unknown"]
    assert owner["properties"]["public_internet"]["type"] == "boolean"
    assert owner["properties"]["public_internet_check"]["const"] == "best-effort"

    sample = build_privacy_status(_inputs())
    jsonschema.validate(instance=sample, schema=outgoing)


def _indefinite(tag: int, *parts: bytes) -> bytes:
    return bytes([tag, 0x80]) + b"".join(parts) + b"\x00\x00"


def _oaep_alg(hash_oid: bytes, mgf_oid: bytes) -> bytes:
    hash_func = _indefinite(0xA0, _indefinite(0x30, hash_oid))
    mgf = _indefinite(
        0xA1,
        _indefinite(0x30, bytes.fromhex("06092a864886f70d010108"), _indefinite(0x30, mgf_oid)),
    )
    return _indefinite(0x30, bytes.fromhex("06092a864886f70d010107"), _indefinite(0x30, hash_func, mgf))


def _gcm_alg(icv: int, nonce_len: int = 12) -> bytes:
    nonce = bytes([0x04, nonce_len]) + b"\x11" * nonce_len
    return _indefinite(
        0x30,
        bytes.fromhex("060960864801650304012e"),
        _indefinite(0x30, nonce, bytes([0x02, 0x01, icv])),
    )


def _auth_gcm_for_ski(
    ski: bytes,
    der: bytes,
    key_octets: int = 256,
    *,
    hash_oid: bytes | None = None,
    mgf_oid: bytes | None = None,
    icv: int = 16,
    nonce_len: int = 12,
    decoy_icv: int | None = None,
    ciphertext: bytes = b"\x80\x01\x00",
) -> bytes:
    """One indefinite AuthEnvelopedData whose recipient is this subject key id.

    ``der`` is embedded so the pinned SubjectPublicKeyInfo is in the file, the
    way the sidecar inserts the recipient certificate. Hash and MGF default to
    SHA-256, and the GCM tag length defaults to 16.
    """
    sha256 = bytes.fromhex("0609608648016503040201")
    keytrans = _indefinite(
        0x30,
        b"\x02\x01\x00",
        bytes([0x80, len(ski)]) + ski,
        _oaep_alg(hash_oid or sha256, mgf_oid or sha256),
        bytes([0x04, 0x82, key_octets >> 8, key_octets & 0xFF]) + bytes(key_octets),
    )
    content = _indefinite(
        0x30,
        bytes.fromhex("06092a864886f70d010701"),
        _gcm_alg(icv, nonce_len),
        ciphertext,
    )
    fields = [b"\x02\x01\x00", _indefinite(0x31, keytrans), content, der]
    if decoy_icv is not None:
        decoy = _indefinite(
            0x30,
            bytes.fromhex("06092a864886f70d010701"),
            _gcm_alg(decoy_icv),
            b"\x80\x01\x00",
        )
        fields.append(_indefinite(0xA2, decoy))
    inner = _indefinite(0x30, *fields)
    return _indefinite(0x30, bytes.fromhex("060b2a864886f70d0109100117"), _indefinite(0xA0, inner))


def test_ski_matches_and_pkcs1_v15_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-67/AD-70: a SKI recipient must equal the pin; PKCS#1 v1.5 is not a seal."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text(
        json.dumps({"schema": "nmr.backup.status.v1"}), encoding="utf-8"
    )
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-ski"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=ski-pin"],
        check=True, capture_output=True,
    )
    der = subprocess.run(
        [openssl, "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True
    ).stdout
    ski = certificate_ski(der)
    assert ski
    pin = outside / "pin"
    pin.write_text(hashlib.sha256(der).hexdigest() + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    _pin_state_ok(tmp_path)
    local = tmp_path / "local"
    local.mkdir()
    dump = local / "20261202T000000Z.dump.cms"
    _enveloped(openssl, cert, dump, b"PGDMP synthetic")
    raw = _with_pinned_cert(dump.read_bytes(), der)
    dump.write_bytes(raw)
    assert dump_matches_pinned_cert(raw, der)
    pkcs1 = raw.replace(bytes.fromhex("2a864886f70d010107"), bytes.fromhex("2a864886f70d010101"), 1)
    dump.write_bytes(pkcs1)
    backups = {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]
    assert backups["status"] != "yes"
    assert "New backup dumps are encrypted" not in backups["statement"]
    swapped = _auth_gcm_for_ski(ski, der)
    assert dump_matches_pinned_cert(swapped, der)
    dump.write_bytes(swapped)
    backups = {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]
    assert backups["status"] == "yes"
    short_key = _auth_gcm_for_ski(ski, der, key_octets=32)
    assert not dump_matches_pinned_cert(short_key, der)
    no_spki = _auth_gcm_for_ski(ski, b"")
    assert not dump_matches_pinned_cert(no_spki, der)
    sha1 = bytes.fromhex("06052b0e03021a")
    sha256 = bytes.fromhex("0609608648016503040201")
    assert not dump_matches_pinned_cert(_auth_gcm_for_ski(ski, der, hash_oid=sha1, mgf_oid=sha1), der)
    assert not dump_matches_pinned_cert(_auth_gcm_for_ski(ski, der, hash_oid=sha256, mgf_oid=sha1), der)
    assert not dump_matches_pinned_cert(_auth_gcm_for_ski(ski, der, hash_oid=sha1, mgf_oid=sha256), der)
    assert not dump_matches_pinned_cert(_auth_gcm_for_ski(ski, der, icv=12), der)
    assert not dump_matches_pinned_cert(_auth_gcm_for_ski(ski, der, icv=4), der)
    assert not dump_matches_pinned_cert(_auth_gcm_for_ski(ski, der, nonce_len=11), der)
    assert dump_matches_pinned_cert(_auth_gcm_for_ski(ski, der, decoy_icv=4), der)
    assert not dump_matches_pinned_cert(_auth_gcm_for_ski(ski, der, icv=4, decoy_icv=16), der)
    wrong = _auth_gcm_for_ski(bytes(len(ski)), der)
    dump.write_bytes(wrong)
    backups = {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]
    assert backups["status"] == "unknown"
    assert "New backup dumps are encrypted" not in backups["statement"]


def test_plain_enveloped_data_and_different_spki_are_not_sealed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-70/AD-67: CBC EnvelopedData and a same-serial different key are not sealed."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text("{}\n", encoding="utf-8")
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-cbc"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-set_serial", "0x51", "-days", "90", "-subj", "/CN=same-subject"],
        check=True, capture_output=True,
    )
    der = subprocess.run(
        [openssl, "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True
    ).stdout
    pin = outside / "pin"
    pin.write_text(hashlib.sha256(der).hexdigest() + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    _pin_state_ok(tmp_path)
    local = tmp_path / "local"
    local.mkdir()
    dump = local / "20261202T000000Z.dump.cms"
    subprocess.run(
        [openssl, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(cert),
         "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256", "-aes256",
         "-in", "/dev/stdin", "-out", str(dump)],
        input=b"PGDMP synthetic", check=True, capture_output=True,
    )
    dump.write_bytes(_with_pinned_cert(dump.read_bytes(), der))

    def backups() -> dict[str, str]:
        return {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]

    assert backups()["status"] == "unknown"
    assert "New backup dumps are encrypted" not in backups()["statement"]
    assert "Local backup dumps are unencrypted" not in backups()["statement"]
    other_key = outside / "other.pem"
    other_cert = outside / "other.pem.crt"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(other_key),
         "-out", str(other_cert), "-set_serial", "0x51", "-days", "90", "-subj", "/CN=same-subject"],
        check=True, capture_output=True,
    )
    other_der = subprocess.run(
        [openssl, "x509", "-in", str(other_cert), "-outform", "DER"], check=True, capture_output=True
    ).stdout
    assert other_der != der
    _enveloped(openssl, other_cert, dump, b"PGDMP synthetic")
    dump.write_bytes(_with_pinned_cert(dump.read_bytes(), other_der))
    assert backups()["status"] == "unknown"
    assert "New backup dumps are encrypted" not in backups()["statement"]
    assert "Local backup dumps are unencrypted" not in backups()["statement"]


def test_plaintext_is_classified_by_content_for_every_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-74: a real dump counts under any name; other bytes are unclassified."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text(
        json.dumps({"schema": "nmr.backup.status.v1"}), encoding="utf-8"
    )
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-plain"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=plain-class"],
        check=True, capture_output=True,
    )
    recipient = load_recipient(cert)
    pin = outside / "pin"
    pin.write_text(recipient.sha256 + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    _pin_state_ok(tmp_path)
    local = tmp_path / "local"
    payload = outside / "plain.bin"
    payload.write_bytes(b"PGDMP synthetic")
    dest = local / "20261202T000000Z.dump.cms"
    dump_and_seal(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())", str(payload)],
        dest,
        recipient,
    )

    def backups() -> dict[str, str]:
        return {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]

    assert backups()["status"] == "yes"
    assert "older local backup dumps" not in backups()["statement"]
    names = (".backup.dump", "old.dump.age", "nightly.dump.cms.partial", ".DS_Store")
    for name in names:
        (local / name).write_bytes(b"PGDMP " + name.encode())
    assert backups()["status"] == "partial"
    assert "4 older local backup dumps" in backups()["statement"]
    assert "New backup dumps are encrypted" in backups()["statement"]
    for name in names:
        (local / name).unlink()
    (tmp_path / "notes.txt").write_text("hello\n", encoding="utf-8")
    assert backups()["status"] == "partial"
    assert backups()["status"] != "yes"
    assert "older local backup dumps" not in backups()["statement"]
    assert "Local backup dumps are unencrypted" not in backups()["statement"]
    # pin-state.json and status.json match the sidecar records. notes.txt does not.
    assert "1 backup file could not be classified" in backups()["statement"]


def test_recorded_pin_failure_with_no_dump_is_cannot_verify(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-75: a refused backup leaves a pin failure and no dump, which is not 'no dumps yet'."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text(
        json.dumps({"pin_reason": "pin_mismatch", "consecutive_failures": 1}),
        encoding="utf-8",
    )
    (tmp_path / "pin-state.json").write_text(
        json.dumps({"pin_reason": "pin_mismatch", "consecutive_failures": 1}),
        encoding="utf-8",
    )
    backups = {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]
    assert backups["status"] == "unknown"
    assert "Sealed status cannot be verified from this container" in backups["statement"]
    assert "No backup dumps yet" not in backups["statement"]
    assert "local backup dumps are unencrypted" not in backups["statement"].lower()


def test_wide_ber_and_oversize_input_are_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-76: a wide BER file and a file over the parse cap do not blow up the page."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text("{}\n", encoding="utf-8")
    local = tmp_path / "local"
    local.mkdir()
    wide = b"\x30\x80" + b"\x02\x01\x00" * (cms_verify.CMS_NODE_LIMIT + 50) + b"\x00\x00"
    (local / "20261202T000000Z.dump.cms").write_bytes(wide)
    body = privacy_status_from_settings()
    backups = {fact["topic"]: fact for fact in body["facts"]}["backups"]
    assert backups["status"] == "unknown"
    assert "New backup dumps are encrypted" not in backups["statement"]
    monkeypatch.setattr(cms_verify, "CMS_PARSE_LIMIT", 32)
    (local / "20261202T000000Z.dump.cms").write_bytes(b"\x30\x80" + b"\x00" * 64)
    body = privacy_status_from_settings()
    backups = {fact["topic"]: fact for fact in body["facts"]}["backups"]
    assert backups["status"] == "unknown"
    assert "New backup dumps are encrypted" not in backups["statement"]


def test_deeply_nested_ber_does_not_crash_the_page(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-71: a deeply nested BER file is not sealed and does not raise."""
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text("{}\n", encoding="utf-8")
    local = tmp_path / "local"
    local.mkdir()
    nested = b"\x30\x80" * 2000 + b"\x00\x00" * 2000
    (local / "20261202T000000Z.dump.cms").write_bytes(nested)
    (local / "deep.ber").write_bytes(nested)
    body = privacy_status_from_settings()
    backups = {fact["topic"]: fact for fact in body["facts"]}["backups"]
    assert backups["status"] == "unknown"
    assert "New backup dumps are encrypted" not in backups["statement"]


def _arm_backup_page(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, status: str) -> None:
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_BACKUP_AGE_RECIPIENT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text(status, encoding="utf-8")


def _page_backups() -> dict[str, str]:
    return {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}["backups"]


def test_large_seal_is_yes_and_appended_bytes_are_not(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-78: a 22MB sidecar seal is yes on the page, and extra bytes are not."""
    _arm_backup_page(
        monkeypatch,
        tmp_path,
        json.dumps({"schema": "nmr.backup.status.v1", "pin_reason": None}),
    )
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-large"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=large-seal"],
        check=True, capture_output=True,
    )
    recipient = load_recipient(cert)
    pin = outside / "pin"
    pin.write_text(recipient.sha256 + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    _pin_state_ok(tmp_path)
    payload = outside / "plain.bin"
    payload.write_bytes(b"PGDMP" + b"\x00" * (22 * 1024 * 1024))
    dest = tmp_path / "local" / "20261203T000000Z.dump.cms"
    dump_and_seal(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())", str(payload)],
        dest,
        recipient,
    )
    assert dest.stat().st_size > 20 * 1024 * 1024
    assert dest.read_bytes().startswith(b"NMHB")
    assert _page_backups()["status"] == "yes"
    assert "could not be classified" not in _page_backups()["statement"]
    original = dest.read_bytes()
    dest.write_bytes(original + b"\ntrailing plaintext\n")
    trailed = _page_backups()
    assert trailed["status"] != "yes"
    assert "New backup dumps are encrypted" not in trailed["statement"]
    assert not dump_matches_pinned_cert(original + b"\ntrailing plaintext\n", recipient.der)


def test_padded_fc_and_compression_are_not_sealed_yes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-74: compression and a padded custom dump block sealed=yes."""
    _arm_backup_page(monkeypatch, tmp_path, json.dumps({"schema": "nmr.backup.status.v1"}))
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-pad"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=padded"],
        check=True, capture_output=True,
    )
    recipient = load_recipient(cert)
    pin = outside / "pin"
    pin.write_text(recipient.sha256 + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    _pin_state_ok(tmp_path)
    payload = outside / "plain.bin"
    payload.write_bytes(b"PGDMP synthetic")
    local = tmp_path / "local"
    dest = local / "20261203T000000Z.dump.cms"
    dump_and_seal(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())", str(payload)],
        dest,
        recipient,
    )
    assert _page_backups()["status"] == "yes"
    names = {
        "padded.fc": b"\x00" * (9 * 1024) + b"PGDMP custom",
        "dump.gz": b"\x1f\x8b" + b"gzip",
        "dump.xz": b"\xfd7zXZ\x00" + b"xz",
        "dump.bz2": b"BZh9",
        "dump.zst": b"\x28\xb5\x2f\xfd" + b"zstd",
        "dump.zlib": b"\x78\x9c" + b"zlib",
    }
    for name, body in names.items():
        (local / name).write_bytes(body)
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert "6 older local backup dumps" in backups["statement"]


def test_sidecar_manifests_are_not_unclassified(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-79: expected sidecar files, including 40 manifests, are not unclassified."""
    _arm_backup_page(
        monkeypatch,
        tmp_path,
        json.dumps({"schema": "nmr.backup.status.v1", "pin_reason": None, "updated_at": "2026-12-03T00:00:00Z"}),
    )
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-mani"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=manifests"],
        check=True, capture_output=True,
    )
    recipient = load_recipient(cert)
    pin = outside / "pin"
    pin.write_text(recipient.sha256 + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    _pin_state_ok(tmp_path)
    (tmp_path / "CURRENT").write_text("20261203T000000Z\n", encoding="utf-8")
    (tmp_path / "backup.lock").write_bytes(b"")
    (tmp_path / "sealed.json").write_text(
        json.dumps({
            "dump_sha256": "ab" * 32,
            "recipient_spki_sha256": "cd" * 32,
            "sole_recipient": True,
            "plaintext_was_pgdmp": True,
            "cert_sha256": recipient.sha256,
        }),
        encoding="utf-8",
    )
    payload = outside / "plain.bin"
    payload.write_bytes(b"PGDMP synthetic")
    local = tmp_path / "local"
    dump_and_seal(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())", str(payload)],
        local / "20261203T000000Z.dump.cms",
        recipient,
    )
    for minute in range(45):
        stamp = f"20260101T00{minute:02d}00Z"
        (local / f"{stamp}.json").write_text(
            json.dumps({"schema": "nmr.backup.v1", "id": stamp}),
            encoding="utf-8",
        )
    assert _page_backups()["status"] == "yes"
    assert "could not be classified" not in _page_backups()["statement"]
    (local / "20260101T004400Z.json").write_text(
        json.dumps({"schema": "not-a-manifest", "id": "20260101T004400Z"}),
        encoding="utf-8",
    )
    assert "1 backup file could not be classified" in _page_backups()["statement"]
    assert _page_backups()["status"] == "partial"
    assert _page_backups()["status"] != "yes"


def test_renamed_dump_does_not_clear_a_recorded_pin_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-84: renaming a genuine dump does not clear a recorded pin failure."""
    _arm_backup_page(
        monkeypatch,
        tmp_path,
        json.dumps({
            "schema": "nmr.backup.status.v1",
            "pin_reason": "pin_mismatch",
            "updated_at": "2026-12-01T00:00:00Z",
        }),
    )
    (tmp_path / "pin-state.json").write_text(
        json.dumps({"pin_reason": "pin_mismatch", "consecutive_failures": 1}),
        encoding="utf-8",
    )
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-stale"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=stale-pin"],
        check=True, capture_output=True,
    )
    recipient = load_recipient(cert)
    pin = outside / "pin"
    pin.write_text(recipient.sha256 + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    payload = outside / "plain.bin"
    payload.write_bytes(b"PGDMP synthetic")
    local = tmp_path / "local"
    older = local / "20261101T000000Z.dump.cms"
    dump_and_seal(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())", str(payload)],
        older,
        recipient,
    )
    assert _page_backups()["status"] == "unknown"
    assert "No backup dumps yet" not in _page_backups()["statement"]
    newer = local / "20261203T000000Z.dump.cms"
    older.rename(newer)
    assert _page_backups()["status"] == "unknown"
    assert _page_backups()["status"] != "yes"
    junk = local / "20261204T000000Z.dump.cms"
    junk.write_bytes(b"not a cms dump")
    assert _page_backups()["status"] != "yes"


def _hybrid_body_start(raw: bytes) -> int:
    """Byte offset of the AES body in an NMHB hybrid seal."""
    cert_len = int.from_bytes(raw[7:9], "big")
    pos = 9 + cert_len + 1568 + 1568
    rsa_len = int.from_bytes(raw[pos : pos + 2], "big")
    return pos + 2 + rsa_len + 4 + 12


def _patch_first_ciphertext(raw: bytes, replacement: bytes) -> bytes:
    if raw.startswith(b"NMHB"):
        start = _hybrid_body_start(raw)
        assert start + len(replacement) <= len(raw)
        patched = bytearray(raw)
        patched[start : start + len(replacement)] = replacement
        return bytes(patched)
    marker = bytes.fromhex("a08004")
    idx = raw.find(marker)
    assert idx != -1
    length_byte = raw[idx + 3]
    if length_byte < 0x80:
        start = idx + 4
        length = length_byte
    elif length_byte == 0x81:
        start = idx + 5
        length = raw[idx + 4]
    elif length_byte == 0x82:
        start = idx + 6
        length = int.from_bytes(raw[idx + 4:idx + 6], "big")
    else:
        raise AssertionError(length_byte)
    assert length >= len(replacement)
    patched = bytearray(raw)
    patched[start:start + len(replacement)] = replacement
    return bytes(patched)


def _chunk_bomb(chunks: int) -> bytes:
    data_oid = bytes.fromhex("06092a864886f70d010701")
    gcm = bytes([0x30, 0x0B]) + bytes.fromhex("060960864801650304012e")
    content = b"\xa0\x80" + (b"\x04\x00" * chunks) + b"\x00\x00"
    eci = b"\x30\x80" + data_oid + gcm + content + b"\x00\x00"
    auth = b"\x30\x80" + b"\x02\x01\x00" + eci + b"\x00\x00"
    explicit = b"\xa0\x80" + auth + b"\x00\x00"
    return b"\x30\x80" + bytes.fromhex("060b2a864886f70d0109100117") + explicit + b"\x00\x00"


def test_plaintext_inside_a_cms_shell_is_not_yes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-82: a real seal whose first ciphertext chunk is PGDMP is not sealed."""
    _arm_backup_page(
        monkeypatch,
        tmp_path,
        json.dumps({"schema": "nmr.backup.status.v1", "pin_reason": None}),
    )
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-shell"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=shell"],
        check=True, capture_output=True,
    )
    recipient = load_recipient(cert)
    pin = outside / "pin"
    pin.write_text(recipient.sha256 + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    _pin_state_ok(tmp_path)
    payload = outside / "plain.bin"
    payload.write_bytes(b"PGDMP" + b"\x00" * 8000)
    dest = tmp_path / "local" / "20261203T000000Z.dump.cms"
    dump_and_seal(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())", str(payload)],
        dest,
        recipient,
    )
    original = dest.read_bytes()
    assert _page_backups()["status"] == "yes"
    monkeypatch.setattr(cms_verify, "CMS_PARSE_LIMIT", 32)
    assert _page_backups()["status"] == "yes"
    monkeypatch.setattr(cms_verify, "CMS_CHUNK_LIMIT", 0)
    limited = _page_backups()
    assert limited["status"] != "yes"
    assert "New backup dumps are encrypted" not in limited["statement"]
    monkeypatch.setattr(cms_verify, "CMS_CHUNK_LIMIT", 500_000)
    assert _page_backups()["status"] == "yes"
    dest.write_bytes(_patch_first_ciphertext(original, b"PGDMP"))
    forged = _page_backups()
    assert forged["status"] != "yes"
    assert "New backup dumps are encrypted" not in forged["statement"]
    dest.write_bytes(_patch_first_ciphertext(original, b"INSERT INTO t VALUES (1);"))
    sql = _page_backups()
    assert sql["status"] != "yes"
    dest.write_bytes(original)
    assert _page_backups()["status"] == "yes"


def test_unclassified_dump_candidates_are_partial(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-74: any dump-candidate beside a seal is partial, never yes."""
    _arm_backup_page(
        monkeypatch,
        tmp_path,
        json.dumps({"schema": "nmr.backup.status.v1", "pin_reason": None}),
    )
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-cand"
    outside.mkdir()
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(outside / "k.pem"),
         "-out", str(cert), "-days", "90", "-subj", "/CN=candidates"],
        check=True, capture_output=True,
    )
    recipient = load_recipient(cert)
    pin = outside / "pin"
    pin.write_text(recipient.sha256 + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    _pin_state_ok(tmp_path)
    payload = outside / "plain.bin"
    payload.write_bytes(b"PGDMP synthetic")
    local = tmp_path / "local"
    dest = local / "20261203T000000Z.dump.cms"
    dump_and_seal(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())", str(payload)],
        dest,
        recipient,
    )
    assert _page_backups()["status"] == "yes"
    files = {
        "late.fc": b"\x00" * (70 * 1024) + b"PGDMP",
        "lead30.fc": b"\x30" + b"\x00" * (70 * 1024) + b"PGDMP",
        "insert.sql": b"INSERT INTO ledger VALUES (1);\n",
        "copy.sql": b"COPY public.ledger (id) FROM stdin;\n1\n\\.\n",
        "cluster.sql": b"--\n-- PostgreSQL database cluster dump\n--\n\\connect postgres\n",
        "frame.lz4": b"\x04\x22\x4d\x18" + b"rest",
        "frame.zip": b"PK\x03\x04" + b"rest",
        "frame.7z": b"7z\xbc\xaf\x27\x1c" + b"rest",
        "frame.sz": b"\xff\x06\x00\x00sNaPpY" + b"rest",
        "dump.b64": base64.b64encode(b"PGDMP synthetic\n"),
    }
    for name, body in files.items():
        (local / name).write_bytes(body)
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert backups["status"] != "yes"
    assert "10 older local backup dumps" in backups["statement"]


def test_malformed_pin_state_with_no_dump_is_cannot_verify(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _arm_backup_page(
        monkeypatch,
        tmp_path,
        json.dumps({"schema": "nmr.backup.status.v1"}),
    )
    (tmp_path / "pin-state.json").write_text("{", encoding="utf-8")
    backups = _page_backups()
    assert backups["status"] == "unknown"
    assert "Sealed status cannot be verified from this container" in backups["statement"]
    assert "No backup dumps yet" not in backups["statement"]


def test_recursive_or_oversize_bookkeeping_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-83: status and manifest reads never raise, and a bad status is unknown."""
    nested = '{"a":' * 10000 + "1" + "}" * 10000
    _arm_backup_page(monkeypatch, tmp_path, nested)
    backups = _page_backups()
    assert backups["status"] == "unknown"
    assert "No backup dumps yet" not in backups["statement"]
    _arm_backup_page(
        monkeypatch,
        tmp_path,
        json.dumps({"schema": "nmr.backup.status.v1"}),
    )
    (tmp_path / "status.json").write_bytes(b"{" + b" " * (1024 * 1024))
    backups = _page_backups()
    assert backups["status"] == "unknown"
    assert "No backup dumps yet" not in backups["statement"]
    (tmp_path / "status.json").write_text(
        json.dumps({"schema": "nmr.backup.status.v1"}),
        encoding="utf-8",
    )
    (tmp_path / "20260101T000000Z.json").write_bytes(b'{"schema":"nmr.backup.v1"}' + b" " * (1024 * 1024))
    backups = _page_backups()
    assert "1 backup file could not be classified" in backups["statement"]


def test_tiny_chunk_bomb_is_unknown_quickly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-83: empty 04 chunks stop at the chunk budget instead of costing seconds."""
    _arm_backup_page(
        monkeypatch,
        tmp_path,
        json.dumps({"schema": "nmr.backup.status.v1"}),
    )
    local = tmp_path / "local"
    local.mkdir()
    (local / "20261203T000000Z.dump.cms").write_bytes(_chunk_bomb(cms_verify.CMS_CHUNK_LIMIT + 1))
    started = time.monotonic()
    backups = _page_backups()
    assert time.monotonic() - started < 5
    assert backups["status"] == "unknown"
    assert "New backup dumps are encrypted" not in backups["statement"]


def test_full_magics_only_and_random_prefixes_do_not_trip() -> None:
    """AD-86: a 2-byte gzip or a loose zlib window is not a plaintext chunk."""
    assert cms_verify._payload_is_plaintext(b"\x1f\x8b\x08" + b"\x00" * 16)
    assert not cms_verify._payload_is_plaintext(b"\x1f\x8b" + b"\x00" * 16)
    assert not cms_verify._payload_is_plaintext(b"\x78\x9c" + b"\x00" * 16)
    assert not cms_verify._payload_is_plaintext(b"\x78\xda" + b"\x00" * 16)
    assert not cms_verify._payload_is_plaintext(b"\x78\x01" + b"\x00" * 16)
    assert not cms_verify._payload_is_plaintext(b"\x78\x5e" + b"\x00" * 16)
    assert cms_verify._payload_is_plaintext(b"BZh9" + b"\x00" * 16)
    assert not cms_verify._payload_is_plaintext(b"BZh" + b"\x00" * 16)
    rng = random.Random(20261203)
    hits = sum(
        cms_verify._payload_is_plaintext(bytes(rng.getrandbits(8) for _ in range(16)))
        for _ in range(100_000)
    )
    assert hits == 0


def test_unclassified_dump_candidate_is_partial_not_yes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-74: a 30 80 shell that is not a seal but carries PGDMP is partial."""
    _arm_backup_page(monkeypatch, tmp_path, json.dumps({"schema": "nmr.backup.status.v1"}))
    _pin_state_ok(tmp_path)
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-shell"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=shell-beside-seal"],
        check=True, capture_output=True,
    )
    recipient = load_recipient(cert)
    pin = outside / "pin"
    pin.write_text(recipient.sha256 + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    local = tmp_path / "local"
    local.mkdir()
    payload = outside / "plain.bin"
    payload.write_bytes(b"PGDMP\x00sealed")
    dump_and_seal(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())", str(payload)],
        local / "20261203T000000Z.dump.cms",
        recipient,
    )
    (local / "20261202T000000Z.other").write_bytes(b"\x30\x80PGDMP\x00\x00")
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert backups["status"] != "yes"
    assert "older local backup dumps" in backups["statement"]


def test_chunk_budget_is_shared_across_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Junk CMS with no pin is unknown, and an empty chunk stops the walk."""
    _arm_backup_page(
        monkeypatch,
        tmp_path,
        json.dumps({"schema": "nmr.backup.status.v1"}),
    )
    local = tmp_path / "local"
    local.mkdir()
    each = cms_verify.CMS_CHUNK_LIMIT // 8
    for index in range(10):
        (local / f"20261203T00000{index}Z.dump.cms").write_bytes(_chunk_bomb(each))
    started = time.monotonic()
    backups = _page_backups()
    assert time.monotonic() - started < 8
    assert backups["status"] == "unknown"


def test_sparse_multigig_file_fails_closed_under_an_address_limit(tmp_path: Path) -> None:
    """AD-85: a multi-GiB sparse file is not read whole and is not a 500."""
    root = Path(__file__).resolve().parents[2]
    backups = tmp_path / "backups"
    local = backups / "local"
    local.mkdir(parents=True)
    giant = local / "20261203T000000Z.dump.cms"
    fd = os.open(giant, os.O_CREAT | os.O_WRONLY, 0o644)
    try:
        os.ftruncate(fd, 4 * 1024**3)
    finally:
        os.close(fd)
    script = """
import os
import resource
import sys
limit = 768 * 1024 * 1024
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
sys.path.insert(0, sys.argv[1])
os.environ["NMR_BACKUP_STATUS_PATH"] = sys.argv[2]
from app.domain.privacy import privacy_status_from_settings
facts = {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}
print("STATUS=" + facts["backups"]["status"])
"""
    ran = subprocess.run(
        [sys.executable, "-c", script, str(root / "backend"), str(backups / "status.json")],
        cwd=root,
        env={
            "PYTHONPATH": str(root / "backend"),
            "ENVIRONMENT": "test",
            "SECRET_KEY": _PAGE_SECRET,
            "DATABASE_URL": _DATABASE,
            "NMR_BIND_HOST": "127.0.0.1",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert ran.returncode == 0, ran.stderr
    assert "STATUS=unknown" in ran.stdout


def test_two_hundred_megabyte_seal_keeps_rss_bounded(tmp_path: Path) -> None:
    """AD-85: a genuine 200MB seal is yes, and the page process does not read it whole."""
    root = Path(__file__).resolve().parents[2]
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-rss"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=rss-seal"],
        check=True, capture_output=True,
    )
    recipient = load_recipient(cert)
    pin = outside / "pin"
    pin.write_text(recipient.sha256 + "\n", encoding="utf-8")
    payload = outside / "plain.bin"
    with payload.open("wb") as handle:
        handle.write(b"PGDMP")
        handle.seek(200 * 1024 * 1024 - 1)
        handle.write(b"\x00")
    backups = tmp_path / "backups"
    local = backups / "local"
    local.mkdir(parents=True)
    dump_and_seal(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())", str(payload)],
        local / "20261203T000000Z.dump.cms",
        recipient,
    )
    (backups / "status.json").write_text(
        json.dumps({"schema": "nmr.backup.status.v1"}), encoding="utf-8"
    )
    (backups / "pin-state.json").write_text(
        json.dumps({"pin_reason": None, "consecutive_failures": 0}),
        encoding="utf-8",
    )
    script = r"""
import os
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["NMR_BACKUP_STATUS_PATH"] = sys.argv[2]
import app.domain.privacy as privacy
privacy._PIN_PATHS = (Path(sys.argv[3]),)
privacy._CERT_PATHS = (Path(sys.argv[4]),)
privacy.pin_owner_uid = lambda _info: 0
def hwm():
    for line in open("/proc/self/status"):
        if line.startswith("VmHWM:"):
            return int(line.split()[1])
    raise SystemExit("no VmHWM")
before = hwm()
facts = {fact["topic"]: fact for fact in privacy.privacy_status_from_settings()["facts"]}
after = hwm()
status = facts["backups"]["status"]
print("STATUS=" + status)
print("GROWTH_KB=" + str(after - before))
"""
    ran = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(root / "backend"),
            str(backups / "status.json"),
            str(pin),
            str(cert),
        ],
        cwd=root,
        env={
            "PYTHONPATH": str(root / "backend"),
            "ENVIRONMENT": "test",
            "SECRET_KEY": _PAGE_SECRET,
            "DATABASE_URL": _DATABASE,
            "NMR_BIND_HOST": "127.0.0.1",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert ran.returncode == 0, ran.stderr
    assert "STATUS=yes" in ran.stdout
    growth = int(ran.stdout.split("GROWTH_KB=")[1].strip())
    assert growth < 64 * 1024


def _install_seal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """One tiny genuine seal, with a readable pin and a clean pin-state."""
    _arm_backup_page(
        monkeypatch,
        tmp_path,
        json.dumps({"schema": "nmr.backup.status.v1"}),
    )
    _pin_state_ok(tmp_path)
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-seal"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=page-seal"],
        check=True, capture_output=True,
    )
    recipient = load_recipient(cert)
    pin = outside / "pin"
    pin.write_text(recipient.sha256 + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    payload = outside / "plain.bin"
    payload.write_bytes(b"PGDMP\x00sealed")
    local = tmp_path / "local"
    dest = local / "20261203T000000Z.dump.cms"
    dump_and_seal(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())", str(payload)],
        dest,
        recipient,
    )
    return dest


def _page_in_child(root: Path, status_path: Path) -> subprocess.CompletedProcess[str]:
    script = """
import os
import sys
sys.path.insert(0, sys.argv[1])
os.environ["NMR_BACKUP_STATUS_PATH"] = sys.argv[2]
from app.domain.privacy import privacy_status_from_settings
facts = {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}
backups = facts["backups"]
print("STATUS=" + backups["status"])
print("STATEMENT=" + backups["statement"])
"""
    return subprocess.run(
        [sys.executable, "-c", script, str(root / "backend"), str(status_path)],
        cwd=root,
        env={
            "PYTHONPATH": str(root / "backend"),
            "ENVIRONMENT": "test",
            "SECRET_KEY": _PAGE_SECRET,
            "DATABASE_URL": _DATABASE,
            "NMR_BIND_HOST": "127.0.0.1",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )


def test_fifo_pin_state_fails_closed_promptly(tmp_path: Path) -> None:
    """AD-88: a FIFO named pin-state.json is unknown, and the open does not block."""
    root = Path(__file__).resolve().parents[2]
    backups = tmp_path / "backups"
    backups.mkdir()
    os.mkfifo(backups / "pin-state.json")
    started = time.monotonic()
    ran = _page_in_child(root, backups / "status.json")
    assert time.monotonic() - started < 8
    assert ran.returncode == 0, ran.stderr
    assert "STATUS=unknown" in ran.stdout
    assert "No backup dumps yet" not in ran.stdout


def test_pin_state_symlink_to_dev_zero_fails_closed_promptly(tmp_path: Path) -> None:
    """AD-88: a pin-state symlink is not followed, including one to /dev/zero."""
    root = Path(__file__).resolve().parents[2]
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "pin-state.json").symlink_to("/dev/zero")
    started = time.monotonic()
    ran = _page_in_child(root, backups / "status.json")
    assert time.monotonic() - started < 8
    assert ran.returncode == 0, ran.stderr
    assert "STATUS=unknown" in ran.stdout
    assert "No backup dumps yet" not in ran.stdout


def test_sixty_retained_seals_stay_yes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-87: a 3 hour interval over the default retention, plus margin, stays yes."""
    dest = _install_seal(monkeypatch, tmp_path)
    raw = dest.read_bytes()
    local = dest.parent
    for index in range(59):
        (local / f"20260101T{index:06d}Z.dump.cms").write_bytes(raw)
    backups = _page_backups()
    assert backups["status"] == "yes"
    assert "could not be classified" not in backups["statement"]


def test_cms_junk_beside_seals_is_partial_not_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-87: a 0.96MB CMS-shaped file over the per-file cap does not starve the seal."""
    dest = _install_seal(monkeypatch, tmp_path)
    junk = _chunk_bomb(cms_verify.CMS_CHUNK_LIMIT + 1)
    assert len(junk) < 1024 * 1024
    assert len(junk) > 900_000
    (dest.parent / "20260101T000000Z.dump.cms").write_bytes(junk)
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert backups["status"] != "unknown"
    assert backups["status"] != "yes"


def test_seal_near_the_write_path_chunk_cap_is_yes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-87: a seal just under the write-path chunk cap still reads yes."""
    _arm_backup_page(
        monkeypatch,
        tmp_path,
        json.dumps({"schema": "nmr.backup.status.v1"}),
    )
    _pin_state_ok(tmp_path)
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-max"
    outside.mkdir()
    key = outside / "k.pem"
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=near-max"],
        check=True, capture_output=True,
    )
    der = subprocess.run(
        [openssl, "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True
    ).stdout
    ski = certificate_ski(der)
    assert ski
    pin = outside / "pin"
    pin.write_text(hashlib.sha256(der).hexdigest() + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    chunks = cms_verify.CMS_CHUNK_LIMIT - 1000
    ciphertext = b"\xa0\x80" + (bytes([0x04, 0x01, 0x7F]) * chunks) + b"\x00\x00"
    local = tmp_path / "local"
    local.mkdir()
    (local / "20261203T000000Z.dump.cms").write_bytes(
        _auth_gcm_for_ski(ski, der, ciphertext=ciphertext)
    )
    backups = _page_backups()
    assert backups["status"] == "yes"


def test_many_tiny_files_fail_closed_quickly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-83: 100,000 tiny junk files hit the file cap and do not stay yes."""
    dest = _install_seal(monkeypatch, tmp_path)
    junk = dest.parent / "junk"
    junk.mkdir()
    for index in range(100_000):
        fd = os.open(junk / f"j{index}", os.O_CREAT | os.O_WRONLY, 0o644)
        os.close(fd)
    started = time.monotonic()
    backups = _page_backups()
    assert time.monotonic() - started < 3
    assert backups["status"] == "unknown"


def test_many_manifest_shaped_files_fail_closed_quickly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-83: 500 manifest-shaped ~1MB files fail closed without reading them all."""
    _install_seal(monkeypatch, tmp_path)
    for index in range(500):
        stamp = f"20260102T{index:06d}Z"
        fd = os.open(tmp_path / f"{stamp}.json", os.O_CREAT | os.O_WRONLY, 0o644)
        try:
            os.write(fd, ('{"schema":"nmr.backup.v1","id":"%s"}' % stamp).encode())
            os.ftruncate(fd, 1024 * 1024 - 64)
        finally:
            os.close(fd)
    started = time.monotonic()
    backups = _page_backups()
    assert time.monotonic() - started < 3
    assert backups["status"] == "unknown"
    assert backups["status"] != "yes"


def test_dump_appended_past_the_prefix_is_partial(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-74: SQL or a custom dump past 128KiB on a seal file is partial, never yes."""
    dest = _install_seal(monkeypatch, tmp_path)
    body = dest.read_bytes()
    if len(body) < 131072:
        body = body + b"\x00" * (131072 - len(body))
    (dest.parent / "20260101T000000Z.leftover").write_bytes(body + b"INSERT INTO t VALUES (1);\nPGDMP")
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert backups["status"] != "yes"
    assert "could not be classified" in backups["statement"]


def test_hardlink_junk_finishes_within_the_wall_clock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-89: hardlinks of one junk file are one parse, and the request stays inside the cap."""
    dest = _install_seal(monkeypatch, tmp_path)
    junk = _chunk_bomb(cms_verify.CMS_CHUNK_LIMIT + 1)
    assert 900_000 < len(junk) < 1024 * 1024
    first = dest.parent / "20260101T000000Z.dump.cms"
    first.write_bytes(junk)
    for index in range(1, 240):
        os.link(first, dest.parent / f"20260101T{index:06d}Z.dump.cms")
    started = time.monotonic()
    backups = _page_backups()
    elapsed = time.monotonic() - started
    assert elapsed < privacy_mod.PAGE_WALL_SECONDS
    assert backups["status"] == "partial"
    assert backups["status"] != "unknown"
    assert "1 backup file could not be classified" in backups["statement"]


def test_flight_from_a_closed_loop_does_not_force_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-102: a leftover scan future from another loop is not an unknown page.

    The HTTP path coalesces one scan per folder. A future left by a closed
    event loop must not make the next caller report unknown when the folder
    is readable. That false unknown is what made the masked tool flake.
    """
    _install_seal(monkeypatch, tmp_path)
    assert _page_backups()["status"] == "yes"
    status_path = str(tmp_path / "status.json")

    async def abandon() -> None:
        privacy_mod._flights[status_path] = asyncio.get_running_loop().create_future()

    asyncio.run(abandon())
    try:
        body = asyncio.run(privacy_mod.privacy_status_for_request())
    finally:
        privacy_mod._flights.pop(status_path, None)
    backups = {fact["topic"]: fact for fact in body["facts"]}["backups"]
    assert backups["status"] == "yes"
    assert backups["status"] != "unknown"


def test_unreadable_subdirectory_is_unknown_not_yes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-90: a directory we cannot list under the backup root is unknown, never yes.

    AD-103: root ignores mode bits, so the check drops CAP_DAC_OVERRIDE and
    CAP_DAC_READ_SEARCH first. A readable directory that holds a dump is
    partial. The same directory at mode 000 or 300 is unknown.
    """
    dest = _install_seal(monkeypatch, tmp_path)
    hidden = dest.parent / "nested"
    hidden.mkdir()
    (hidden / "secret.dump").write_bytes(b"PGDMP hidden")
    outside = tmp_path.parent / f"{tmp_path.name}-seal"
    script = r"""
import ctypes
import os
import sys
from pathlib import Path

class _Header(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]

class _Data(ctypes.Structure):
    _fields_ = [
        ("effective", ctypes.c_uint32),
        ("permitted", ctypes.c_uint32),
        ("inheritable", ctypes.c_uint32),
    ]

def drop_dac() -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, "capset") or not hasattr(libc, "capget"):
        if os.geteuid() == 0:
            raise OSError("capset is required so root cannot read mode 000")
        return
    header = _Header(0x20080522, 0)
    data = (_Data * 2)()
    if libc.capget(ctypes.byref(header), data) != 0:
        if os.geteuid() == 0:
            raise OSError(ctypes.get_errno(), "capget failed")
        return
    mask = (~((1 << 1) | (1 << 2))) & 0xFFFFFFFF
    for item in data:
        item.effective &= mask
        item.permitted &= mask
        item.inheritable &= mask
    if libc.capset(ctypes.byref(header), data) != 0 and os.geteuid() == 0:
        raise OSError(ctypes.get_errno(), "capset failed")

sys.path.insert(0, sys.argv[1])
os.environ["NMR_BACKUP_STATUS_PATH"] = sys.argv[2]
drop_dac()
import app.domain.privacy as privacy
privacy._PIN_PATHS = (Path(sys.argv[3]),)
privacy._CERT_PATHS = (Path(sys.argv[4]),)
privacy.pin_owner_uid = lambda info: 0
hidden = sys.argv[5]

def status_for(mode: int) -> str:
    os.chmod(hidden, mode)
    facts = {fact["topic"]: fact for fact in privacy.privacy_status_from_settings()["facts"]}
    return facts["backups"]["status"]

try:
    print("READABLE=" + status_for(0o755))
    print("BLOCKED=" + status_for(0o000))
    print("WRITEONLY=" + status_for(0o300))
finally:
    os.chmod(hidden, 0o700)
"""
    try:
        ran = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(ROOT / "backend"),
                str(tmp_path / "status.json"),
                str(outside / "pin"),
                str(outside / "c.pem"),
                str(hidden),
            ],
            cwd=ROOT,
            env={
                "PYTHONPATH": str(ROOT / "backend"),
                "ENVIRONMENT": "test",
                "SECRET_KEY": _PAGE_SECRET,
                "DATABASE_URL": _DATABASE,
                "NMR_BIND_HOST": "127.0.0.1",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    finally:
        os.chmod(hidden, 0o700)
    assert ran.returncode == 0, ran.stderr
    assert "READABLE=partial" in ran.stdout
    assert "BLOCKED=unknown" in ran.stdout
    assert "WRITEONLY=unknown" in ran.stdout
    assert "BLOCKED=yes" not in ran.stdout
    assert "WRITEONLY=yes" not in ran.stdout


def test_empty_dirs_fifos_and_symlinks_fail_closed_at_the_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-98: empty dirs, FIFOs, and symlinks are capped. Over the cap is unknown, not yes."""
    dest = _install_seal(monkeypatch, tmp_path)
    for index in range(8):
        (tmp_path / f"empty-{index}").mkdir()
    assert _page_backups()["status"] == "yes"
    for index in range(8):
        (tmp_path / f"empty-{index}").rmdir()

    limit = privacy_mod.PAGE_NOISE_LIMIT
    for index in range(limit + 1):
        (tmp_path / f"dir-{index}").mkdir()
    started = time.monotonic()
    backups = _page_backups()
    assert time.monotonic() - started < 3
    assert backups["status"] == "unknown"
    assert backups["status"] != "yes"
    for index in range(limit + 1):
        (tmp_path / f"dir-{index}").rmdir()

    for index in range(limit + 1):
        os.mkfifo(tmp_path / f"fifo-{index}")
    backups = _page_backups()
    assert backups["status"] == "unknown"
    assert backups["status"] != "yes"
    for index in range(limit + 1):
        (tmp_path / f"fifo-{index}").unlink()

    for index in range(limit + 1):
        (tmp_path / f"link-{index}").symlink_to(dest.name)
    backups = _page_backups()
    assert backups["status"] == "unknown"
    assert backups["status"] != "yes"


def test_ds_store_tail_past_the_prefix_is_not_yes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-99: bytes outside a Bud1 store are judged. A late dump is not yes.

    A marker past the first 128 KiB of the tail is a dump. Other unparsed
    bytes fail the page closed. A zero tail is still a Finder store.
    """
    _install_seal(monkeypatch, tmp_path)
    store = _minimal_ds_store()
    pad = b"\x00" * (128 * 1024)
    marked = store + pad + b"PGDMP past the prefix window"
    assert len(marked) <= 1024 * 1024
    (tmp_path / ".DS_Store").write_bytes(marked)
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert backups["status"] != "yes"
    (tmp_path / ".DS_Store").write_bytes(store + pad + b"unparsed-bytes-not-a-dump")
    backups = _page_backups()
    assert backups["status"] == "unknown"
    assert backups["status"] != "yes"
    (tmp_path / ".DS_Store").write_bytes(store + pad)
    backups = _page_backups()
    assert backups["status"] == "yes"


def test_finder_ds_store_magic_is_ignored_not_the_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-91/AD-95: a real Bud1 store is ignored by its structure, and the name alone is not enough."""
    _install_seal(monkeypatch, tmp_path)
    store = _minimal_ds_store()
    (tmp_path / ".DS_Store").write_bytes(store)
    (tmp_path / "renamed-store").write_bytes(store)
    backups = _page_backups()
    assert backups["status"] == "yes"
    assert "could not be classified" not in backups["statement"]
    (tmp_path / ".DS_Store").write_bytes(b"PGDMP not a finder store")
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert backups["status"] != "yes"


def test_icloud_age_replica_is_expected_and_plaintext_still_counts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-91: an age replica under icloud is expected; a plaintext file there still counts."""
    _install_seal(monkeypatch, tmp_path)
    icloud = tmp_path / "icloud"
    icloud.mkdir()
    (icloud / "20260101T000000Z.dump.age").write_bytes(_age_replica(bytes(range(64))))
    backups = _page_backups()
    assert backups["status"] == "yes"
    assert "could not be classified" not in backups["statement"]
    (icloud / "loose.dump").write_bytes(b"PGDMP plaintext replica")
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert backups["status"] != "yes"
    assert "1 older local backup dumps" in backups["statement"]


def test_certificate_fifo_and_symlink_fail_closed_promptly(tmp_path: Path) -> None:
    """AD-88: the recipient certificate uses the same non-blocking regular-file reader."""
    root = Path(__file__).resolve().parents[2]
    script = """
import os
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root = Path(sys.argv[2])
kind = sys.argv[3]
os.environ["NMR_BACKUP_STATUS_PATH"] = str(root / "status.json")
os.environ["ENVIRONMENT"] = "test"
os.environ["SECRET_KEY"] = sys.argv[4]
os.environ["DATABASE_URL"] = sys.argv[5]
os.environ["NMR_BIND_HOST"] = "127.0.0.1"
from app.domain import privacy as privacy_mod
cert = root / "recipient.pem"
if kind == "fifo":
    os.mkfifo(cert)
else:
    cert.symlink_to("/dev/zero")
privacy_mod._CERT_PATHS = (cert,)
privacy_mod._PIN_PATHS = (root / "pin",)
privacy_mod.pin_owner_uid = lambda _info: 0
(root / "pin").write_text("ab" * 32 + "\\n", encoding="utf-8")
(root / "status.json").write_text('{"schema":"nmr.backup.status.v1"}', encoding="utf-8")
(root / "pin-state.json").write_text(
    '{"pin_reason": null, "consecutive_failures": 0}', encoding="utf-8"
)
local = root / "local"
local.mkdir()
(local / "20260101T000000Z.dump.cms").write_bytes(b"\\x30\\x80not-a-seal")
from app.domain.privacy import privacy_status_from_settings
facts = {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}
print("STATUS=" + facts["backups"]["status"])
"""
    for kind in ("fifo", "symlink"):
        folder = tmp_path / kind
        folder.mkdir()
        started = time.monotonic()
        ran = subprocess.run(
            [sys.executable, "-c", script, str(root), str(folder), kind, _PAGE_SECRET, _DATABASE],
            cwd=root,
            env={"PYTHONPATH": str(root / "backend"), "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        assert time.monotonic() - started < 3, kind
        assert ran.returncode == 0, ran.stderr
        assert "STATUS=unknown" in ran.stdout


def test_local_symlink_is_not_the_latest_dump(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-88: a symlink at backups/local is not followed to a seal outside the folder."""
    dest = _install_seal(monkeypatch, tmp_path)
    real = dest.parent
    outside = tmp_path / "sealed-elsewhere"
    real.rename(outside)
    (tmp_path / "local").symlink_to(outside, target_is_directory=True)
    backups = _page_backups()
    assert backups["status"] != "yes"


def test_concurrent_privacy_loads_do_not_block_health(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-89: many privacy loads leave a trivial route free."""
    _arm_backup_page(monkeypatch, tmp_path, '{"schema":"nmr.backup.status.v1"}')
    _pin_state_ok(tmp_path)

    def slow(status_path: str):
        time.sleep(1.2)
        return "empty", 0, 0

    monkeypatch.setattr(privacy_mod, "_backup_sealing", slow)
    from app.auth.deps import get_current_user
    from app.main import app
    from httpx import ASGITransport, AsyncClient

    app.dependency_overrides[get_current_user] = lambda: {
        "id": 1,
        "role": "owner",
        "is_active": True,
        "is_automation": False,
    }

    async def run() -> tuple[float, int, int]:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            async def one() -> int:
                response = await client.get("/api/privacy/status")
                return response.status_code

            tasks = [asyncio.create_task(one()) for _ in range(44)]
            await asyncio.sleep(0.05)
            started = time.monotonic()
            health = await client.get("/health")
            elapsed = time.monotonic() - started
            codes = await asyncio.gather(*tasks)
        return elapsed, health.status_code, codes[0]

    try:
        elapsed, health_status, privacy_status_code = asyncio.run(run())
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert privacy_status_code == 200
    assert health_status == 200
    assert elapsed < 0.5


def _minimal_ds_store() -> bytes:
    """One empty Bud1 allocator, the layout a real Finder store opens with."""
    header = struct.pack(
        ">I4sIII16s",
        1,
        b"Bud1",
        2048,
        1264,
        2048,
        b"\x00" * 16,
    )
    free = [struct.pack(">5I", 0, 0, 0, 0, 0)]
    for width in range(5, 11):
        free.append(struct.pack(">II", 1, 2**width))
    free.append(struct.pack(">I", 0))
    for width in range(12, 31):
        free.append(struct.pack(">II", 1, 2**width))
    free.append(struct.pack(">I", 0))
    root = b"".join(
        [
            struct.pack(">III", 1, 0, 2048 | 5),
            struct.pack(">I", 0) * 255,
            struct.pack(">I", 0),
            *free,
        ]
    )
    assert len(root) == 1264
    return header + (b"\x00" * 2016) + root


def _age_replica(payload: bytes) -> bytes:
    """A full age header plus ``payload`` bytes after the MAC line."""
    key = base64.b64encode(b"\x11" * 32)
    mac = base64.b64encode(b"\x22" * 32)
    return (
        b"age-encryption.org/v1\n"
        + b"-> X25519 " + key + b"\n"
        + key + b"\n"
        + b"--- " + mac + b"\n"
        + payload
    )


def _write_sparse_seal(path: Path, ski: bytes, der: bytes, total: int) -> None:
    """A pinned AuthEnvelopedData of ``total`` bytes whose ciphertext is a hole."""
    marker = b"\xa0\x80" + bytes([0x04, 0x83, 0, 0, 0]) + b"\x00\x00"
    body = _auth_gcm_for_ski(ski, der, ciphertext=marker)
    token = bytes([0x04, 0x83, 0, 0, 0])
    idx = body.find(token)
    assert idx > 0
    payload = total - len(body)
    assert payload > 64
    header = bytes([0x04, 0x83]) + payload.to_bytes(3, "big")
    prefix = body[:idx] + header
    suffix = body[idx + len(token):]
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o644)
    try:
        os.write(fd, prefix)
        os.lseek(fd, len(prefix) + payload, os.SEEK_SET)
        os.write(fd, suffix)
    finally:
        os.close(fd)


def test_multimegabyte_seals_read_yes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-92: header and trailer only, so many multi-megabyte seals stay yes."""
    _arm_backup_page(monkeypatch, tmp_path, json.dumps({"schema": "nmr.backup.status.v1"}))
    _pin_state_ok(tmp_path)
    openssl = shutil.which("openssl")
    assert openssl
    outside = tmp_path.parent / f"{tmp_path.name}-mib"
    outside.mkdir()
    cert = outside / "c.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(outside / "k.pem"),
         "-out", str(cert), "-days", "90", "-subj", "/CN=mib-seal"],
        check=True, capture_output=True,
    )
    der = subprocess.run(
        [openssl, "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True
    ).stdout
    ski = certificate_ski(der)
    assert ski
    pin = outside / "pin"
    pin.write_text(hashlib.sha256(der).hexdigest() + "\n", encoding="utf-8")
    _use_root_pin(monkeypatch, pin, cert)
    local = tmp_path / "local"
    local.mkdir()
    for size, count in (
        (1 * 1024 * 1024, 39),
        (2 * 1024 * 1024, 39),
        (4 * 1024 * 1024, 39),
        (8 * 1024 * 1024, 39),
        (8 * 1024 * 1024, 60),
    ):
        for old in local.glob("*.dump.cms"):
            old.unlink()
        for index in range(count):
            _write_sparse_seal(local / f"20260101T{index:06d}Z.dump.cms", ski, der, size)
        backups = _page_backups()
        assert backups["status"] == "yes", (size, count, backups["statement"])
        assert backups["status"] != "unknown"


def test_wide_tree_is_unknown_quickly_with_bounded_memory(tmp_path: Path) -> None:
    """AD-93: 300,000 files stop at the file cap without a second unbounded walk."""
    root = Path(__file__).resolve().parents[2]
    folder = tmp_path / "wide"
    folder.mkdir()
    (folder / "status.json").write_text('{"schema":"nmr.backup.status.v1"}', encoding="utf-8")
    nest = folder / "files"
    nest.mkdir()
    for index in range(300_000):
        fd = os.open(nest / f"f{index}", os.O_CREAT | os.O_WRONLY, 0o644)
        os.close(fd)
    script = r"""
import asyncio
import os
import sys
import time
sys.path.insert(0, sys.argv[1])
os.environ["NMR_BACKUP_STATUS_PATH"] = sys.argv[2]
os.environ["ENVIRONMENT"] = "test"
os.environ["SECRET_KEY"] = sys.argv[3]
os.environ["DATABASE_URL"] = sys.argv[4]
os.environ["NMR_BIND_HOST"] = "127.0.0.1"

def rss():
    for line in open("/proc/self/status"):
        if line.startswith("VmRSS:"):
            return int(line.split()[1])
    raise SystemExit("no VmRSS")

from app.domain.privacy import privacy_status_for_request
before = rss()
started = time.monotonic()
page = asyncio.run(privacy_status_for_request())
elapsed = time.monotonic() - started
after = rss()
facts = {fact["topic"]: fact for fact in page["facts"]}
print("STATUS=" + facts["backups"]["status"])
print("ELAPSED=" + str(elapsed))
print("GROWTH_KB=" + str(after - before))
"""
    ran = subprocess.run(
        [sys.executable, "-c", script, str(root / "backend"), str(folder / "status.json"), _PAGE_SECRET, _DATABASE],
        cwd=root,
        env={"PYTHONPATH": str(root / "backend"), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert ran.returncode == 0, ran.stderr
    assert "STATUS=unknown" in ran.stdout
    elapsed = float(ran.stdout.split("ELAPSED=")[1].split()[0])
    growth = int(ran.stdout.split("GROWTH_KB=")[1].strip())
    assert elapsed < 2
    assert growth < 64 * 1024


def test_deep_tree_is_unknown_not_a_server_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-94: a 1,200-deep tree is unknown, including on the HTTP route."""
    _install_seal(monkeypatch, tmp_path)
    node = tmp_path / "deep"
    node.mkdir()
    for _ in range(1200):
        node = node / "d"
        node.mkdir()
    from app.auth.deps import get_current_user
    from app.main import app
    from httpx import ASGITransport, AsyncClient

    app.dependency_overrides[get_current_user] = lambda: {
        "id": 1,
        "role": "owner",
        "is_active": True,
        "is_automation": False,
    }

    async def run() -> tuple[int, str]:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/privacy/status")
            body = response.json()
            facts = {fact["topic"]: fact for fact in body["facts"]}
            return response.status_code, facts["backups"]["status"]

    try:
        backups = _page_backups()
        assert backups["status"] == "unknown"
        assert backups["status"] != "yes"
        status_code, status = asyncio.run(run())
        assert status_code == 200
        assert status == "unknown"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        # pytest removes tmp_path recursively, and a 1,200-deep chain overflows that.
        chain = [tmp_path / "deep"]
        cursor = chain[0]
        while True:
            children = list(cursor.iterdir())
            if not children:
                break
            cursor = children[0]
            chain.append(cursor)
        for directory in reversed(chain):
            directory.rmdir()


def test_bud1_and_age_prefixes_do_not_hide_plaintext(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-95: a Bud1 or age prefix with a dump or plaintext behind it is partial."""
    _install_seal(monkeypatch, tmp_path)
    store = bytearray(_minimal_ds_store())
    store[36:41] = b"PGDMP"
    (tmp_path / ".DS_Store").write_bytes(bytes(store))
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert backups["status"] != "yes"
    (tmp_path / ".DS_Store").unlink()

    sql = bytearray(_minimal_ds_store())
    sql[36:64] = b"INSERT INTO t VALUES (1);\n"
    (tmp_path / "renamed-store").write_bytes(bytes(sql))
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert backups["status"] != "yes"
    (tmp_path / "renamed-store").unlink()

    huge = tmp_path / "notes"
    fd = os.open(huge, os.O_CREAT | os.O_WRONLY, 0o644)
    try:
        os.write(fd, b"\x00\x00\x00\x01Bud1" + (b"hello this is plaintext not a finder store\n" * 200))
        os.ftruncate(fd, 40 * 1024 * 1024)
    finally:
        os.close(fd)
    started = time.monotonic()
    backups = _page_backups()
    assert time.monotonic() - started < 2
    assert backups["status"] == "partial"
    assert backups["status"] != "yes"
    huge.unlink()

    icloud = tmp_path / "icloud"
    icloud.mkdir()
    (icloud / "20260101T000000Z.dump.age").write_bytes(
        _age_replica(b"hello this is plaintext, not age ciphertext.\n" * 4)
    )
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert backups["status"] != "yes"


def test_bud1_exemption_does_not_run_before_the_plaintext_scan(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-106: a dump marker inside a parsed Bud1 store is still a dump.

    The Finder exemption may ignore a real store only after the plaintext
    scan. Bytes the allocator covers are part of that scan.
    """
    _install_seal(monkeypatch, tmp_path)
    store = bytearray(_minimal_ds_store())
    # Header padding is inside the parsed store, so a valid Bud1 parse
    # currently skips the plaintext scan.
    store[20:25] = b"PGDMP"
    (tmp_path / ".DS_Store").write_bytes(bytes(store))
    backups = _page_backups()
    assert backups["status"] == "partial"
    assert backups["status"] != "yes"


def test_stale_ds_store_bytes_are_not_treated_as_a_finder_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-105: leftover or truncated .DS_Store bytes stay classified."""
    _install_seal(monkeypatch, tmp_path)
    (tmp_path / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1stale-finder-bytes")
    backups = _page_backups()
    assert backups["status"] != "yes"
    (tmp_path / ".DS_Store").write_bytes(_minimal_ds_store() + b"stale-tail")
    backups = _page_backups()
    assert backups["status"] != "yes"


def test_dump_named_symlink_is_partial_and_not_followed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AD-96: a symlink named like a dump is unclassified and its target is not opened."""
    dest = _install_seal(monkeypatch, tmp_path)
    fifo = tmp_path / "held-fifo"
    os.mkfifo(fifo)
    (dest.parent / "20260101T000000Z.dump.cms").symlink_to(fifo)
    outside = tmp_path.parent / f"{tmp_path.name}-seal"
    root = Path(__file__).resolve().parents[2]
    script = r"""
import os
import sys
import time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["NMR_BACKUP_STATUS_PATH"] = sys.argv[2]
os.environ["ENVIRONMENT"] = "test"
os.environ["SECRET_KEY"] = sys.argv[3]
os.environ["DATABASE_URL"] = sys.argv[4]
os.environ["NMR_BIND_HOST"] = "127.0.0.1"
import app.domain.privacy as privacy
privacy._PIN_PATHS = (Path(sys.argv[5]),)
privacy._CERT_PATHS = (Path(sys.argv[6]),)
privacy.pin_owner_uid = lambda _info: 0
started = time.monotonic()
from app.domain.privacy import privacy_status_from_settings
facts = {fact["topic"]: fact for fact in privacy_status_from_settings()["facts"]}
print("STATUS=" + facts["backups"]["status"])
print("ELAPSED=" + str(time.monotonic() - started))
"""
    started = time.monotonic()
    ran = subprocess.run(
        [
            sys.executable, "-c", script,
            str(root / "backend"),
            str(tmp_path / "status.json"),
            _PAGE_SECRET,
            _DATABASE,
            str(outside / "pin"),
            str(outside / "c.pem"),
        ],
        cwd=root,
        env={"PYTHONPATH": str(root / "backend"), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=8,
        check=False,
    )
    assert time.monotonic() - started < 3
    assert ran.returncode == 0, ran.stderr
    assert "STATUS=partial" in ran.stdout
    assert "STATUS=yes" not in ran.stdout
