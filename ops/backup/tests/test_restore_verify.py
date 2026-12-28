"""NMR-348: dump → restore to a second database; restored_ok only after verify."""

import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import psycopg2
import pytest
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT

from nmr_backup.hybrid import decrypt_dump, install_test_recipient_kem
from nmr_backup.dump import dump_database
from nmr_backup.pipeline import run_backup
from nmr_backup.seal import load_recipient
from nmr_backup.restore import restore_database
from nmr_backup.verify import restored_ok_from_manifest, table_counts, verify_restore


def _database_url() -> str:
    url = (os.environ.get("TEST_DATABASE_URL") or "").strip()
    if not url.startswith("postgresql://"):
        pytest.skip("TEST_DATABASE_URL must be a postgresql:// URL")
    return url


def _psql_ident(name: str) -> str:
    if not name.replace("_", "").isalnum():
        raise ValueError("unsafe database name")
    return name


def _admin_url(url: str) -> str:
    return url.rsplit("/", 1)[0] + "/postgres"


def _sibling_url(url: str, dbname: str) -> str:
    return url.rsplit("/", 1)[0] + "/" + dbname


def _drop_create(url: str, dbname: str) -> None:
    ident = _psql_ident(dbname)
    conn = psycopg2.connect(_admin_url(url))
    conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    try:
        with conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS {ident}")
            cur.execute(f"CREATE DATABASE {ident}")
    finally:
        conn.close()


def _drop(url: str, dbname: str) -> None:
    ident = _psql_ident(dbname)
    conn = psycopg2.connect(_admin_url(url))
    conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s AND pid <> pg_backend_pid()
                """,
                (ident,),
            )
            cur.execute(f"DROP DATABASE IF EXISTS {ident}")
    finally:
        conn.close()


def _seed_ledger(url: str) -> None:
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE ledger_entries (
                    id SERIAL PRIMARY KEY,
                    payee TEXT NOT NULL,
                    amount NUMERIC(14, 2) NOT NULL
                )
                """
            )
            cur.execute(
                "INSERT INTO ledger_entries (payee, amount) VALUES (%s, %s)",
                ("Coffee", "-4.50"),
            )
        conn.commit()
    finally:
        conn.close()


def test_dump_restore_matches_table_counts_and_known_row(tmp_path: Path) -> None:
    source_url = _database_url()
    source_name = "nmr_v2_backup_src"
    dest_name = "nmr_v2_backup_itest"
    source = _sibling_url(source_url, source_name)
    dest = _sibling_url(source_url, dest_name)
    _drop_create(source_url, source_name)
    _drop_create(source_url, dest_name)
    try:
        _seed_ledger(source)
        dump_path = tmp_path / "fixture.dump"
        dump_database(source, dump_path)
        restore_database(dump_path, dest)
        assert table_counts(source) == table_counts(dest)
        assert table_counts(dest)["ledger_entries"] == 1
        conn = psycopg2.connect(dest)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT payee, amount::text FROM ledger_entries")
                payee, amount = cur.fetchone()
        finally:
            conn.close()
        assert payee == "Coffee"
        assert amount.startswith("-4.50")
    finally:
        _drop(source_url, source_name)
        _drop(source_url, dest_name)


def _throwaway_cert(tmp_path: Path) -> tuple[Path, Path]:
    key, cert = tmp_path / "throwaway.key", tmp_path / "throwaway.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "90", "-subj", "/CN=nmr-backup-test-only"],
        check=True, capture_output=True,
    )
    install_test_recipient_kem(cert)
    return key, cert


def test_run_backup_sets_restored_ok_after_verify(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source_url = _database_url()
    source_name = "nmr_v2_backup_src2"
    source = _sibling_url(source_url, source_name)
    _drop_create(source_url, source_name)
    keys = tmp_path / "keys"
    keys.mkdir()
    key, cert = _throwaway_cert(keys)
    root = tmp_path / "root"
    monkeypatch.setattr("nmr_backup.pin.owner_uid", lambda _path: 0)
    pinned = load_recipient(cert)
    pin_dir = keys / "pin"
    pin_dir.mkdir()
    pin_dir.chmod(0o755)
    pin = pin_dir / "backup-recipient.sha256"
    pin.write_text(pinned.sha256 + "\n", encoding="utf-8")
    pin.chmod(0o644)
    accepted = pin_dir / "backup-recipient.accepted"
    accepted.write_text(pinned.sha256 + "\n", encoding="utf-8")
    accepted.chmod(0o644)
    try:
        _seed_ledger(source)
        result = run_backup(
            database_url=source,
            backup_root=root,
            icloud_dir=root / "icloud",
            recipient="",
            now=datetime(2026, 9, 6, 15, 30, 1, tzinfo=timezone.utc),
            recipient_cert=cert,
            recipient_pin_path=pin,
            recipient_ack_path=pin_dir / "backup-recipient.ack",
            recipient_accepted_path=accepted,
        )
        assert result.manifest["restored_ok"] is True
        assert result.manifest["table_counts"]["ledger_entries"] == 1
        assert result.dump_path.name == "20260906T153001Z.dump.cms"
        record = json.loads((root / "sealed.json").read_text(encoding="utf-8"))
        assert record["dump_sha256"] == hashlib.sha256(result.dump_path.read_bytes()).hexdigest()
        assert record["sole_recipient"] is True
        assert record["plaintext_was_pgdmp"] is True
        assert "pin_sha256" not in record
        assert record["cert_sha256"] == pinned.sha256
        assert result.manifest["encryption"]["scheme"].startswith("cms-")
        assert result.status["local_encryption"].startswith("cms-")
        # No plaintext custom-format dump anywhere under the backup root.
        for path in root.rglob("*"):
            if path.is_file():
                assert not path.read_bytes().startswith(b"PGDMP"), path
        seed = key.with_name(key.stem + ".mlkem1024.seed")
        plain = decrypt_dump(result.dump_path.read_bytes(), key.read_bytes(), seed.read_bytes())
        assert plain.startswith(b"PGDMP")
        assert hashlib.sha256(plain).hexdigest() == result.manifest["encryption"]["plaintext_sha256"]
    finally:
        _drop(source_url, source_name)


def test_run_backup_plaintext_only_when_explicitly_allowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NMR_BACKUP_PLAINTEXT_OPT_IN", "1")
    source_url = _database_url()
    source_name = "nmr_v2_backup_src3"
    source = _sibling_url(source_url, source_name)
    _drop_create(source_url, source_name)
    try:
        _seed_ledger(source)
        result = run_backup(
            database_url=source,
            backup_root=tmp_path,
            icloud_dir=tmp_path / "icloud",
            recipient="",
            now=datetime(2026, 9, 6, 15, 30, 1, tzinfo=timezone.utc),
            allow_plaintext=True,
        )
        assert result.manifest["restored_ok"] is True
        assert result.manifest["table_counts"]["ledger_entries"] == 1
    finally:
        _drop(source_url, source_name)


def test_restored_ok_false_when_verify_skipped() -> None:
    assert verify_restore(Path("/no/such.dump"), verify_database_url=None) is False
    assert restored_ok_from_manifest({"restored_ok": False}) is False
