"""NMR-348: restore script refuses to run without RESTORE_CONFIRM=nmr_v2."""

import hashlib
import json
import os
import subprocess
from pathlib import Path

from nmr_backup.hybrid import install_test_recipient_kem, wrap_cms
from nmr_backup.seal import load_recipient

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "restore-nmr.sh"


def test_restore_script_requires_typed_confirm() -> None:
    env = os.environ.copy()
    env.pop("RESTORE_CONFIRM", None)
    completed = subprocess.run(
        ["bash", str(SCRIPT), "20260906T153001Z"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert completed.returncode != 0
    assert "RESTORE_CONFIRM=nmr_v2" in completed.stderr


def _run(tmp_path: Path, **env_over: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    for key in ("RESTORE_CONFIRM", "NMR_RESTORE_DB", "NMR_RESTORE_SCRATCH", "NMR_BACKUP_DUMP", "NMR_RESTORE_VIA",
                "NMR_BACKUP_KEY", "NMR_BACKUP_MLKEM_SEED", "NMR_OPENSSL", "NMR_RESTORE_ALLOW_PLAINTEXT_PREDUMP"):
        env.pop(key, None)
    env["PATH"] = str(tmp_path / "nobin") + os.pathsep + env.get("PATH", "")
    env.update(env_over)
    return subprocess.run(["bash", str(SCRIPT), "20261027T153021Z"], check=False, capture_output=True, text=True, env=env)


def test_scratch_restore_refuses_live_database(tmp_path: Path) -> None:
    done = _run(tmp_path, NMR_RESTORE_SCRATCH="1", NMR_RESTORE_DB="nmr_v2", RESTORE_CONFIRM="nmr_v2")
    assert done.returncode != 0
    assert "can't target the live database" in done.stderr


def test_scratch_restore_needs_restore_prefix(tmp_path: Path) -> None:
    done = _run(tmp_path, NMR_RESTORE_SCRATCH="1", NMR_RESTORE_DB="postgres", RESTORE_CONFIRM="postgres")
    assert done.returncode != 0
    assert "start with nmr_v2_restore" in done.stderr


def test_other_database_needs_scratch_flag(tmp_path: Path) -> None:
    done = _run(tmp_path, NMR_RESTORE_DB="nmr_v2_restore_x", RESTORE_CONFIRM="nmr_v2_restore_x")
    assert done.returncode != 0
    assert "needs NMR_RESTORE_SCRATCH=1" in done.stderr


def test_confirm_must_name_the_target(tmp_path: Path) -> None:
    done = _run(tmp_path, NMR_RESTORE_SCRATCH="1", NMR_RESTORE_DB="nmr_v2_restore_x", RESTORE_CONFIRM="nmr_v2")
    assert done.returncode != 0
    assert "RESTORE_CONFIRM=nmr_v2_restore_x" in done.stderr


def test_checksum_mismatch_stops_before_any_database_step(tmp_path: Path) -> None:
    dump = tmp_path / "20261027T153021Z.dump"
    dump.write_bytes(b"PGDMP not really")
    (tmp_path / "20261027T153021Z.json").write_text(json.dumps({"sha256": "0" * 64, "table_counts": {"accounts": 1}}))
    marker = tmp_path / "docker-called"
    nobin = tmp_path / "nobin"
    nobin.mkdir()
    fake = nobin / "docker"
    fake.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    fake.chmod(0o755)
    done = _run(tmp_path, NMR_RESTORE_SCRATCH="1", NMR_RESTORE_DB="nmr_v2_restore_x",
                RESTORE_CONFIRM="nmr_v2_restore_x", NMR_BACKUP_DUMP=str(dump))
    assert done.returncode != 0
    assert "Checksum mismatch" in done.stderr
    assert not marker.exists()


def test_default_path_uses_backup_container_tools() -> None:
    text = SCRIPT.read_text()
    assert 'VIA="${NMR_RESTORE_VIA:-backup}"' in text
    # the old default restored with the postgres:15 image's pg_restore, which can't read pg17 dumps
    assert 'docker exec -i "$CONTAINER" pg_restore' not in text


def _sealed_fixture(tmp_path: Path, *, plaintext_sha: str | None = None) -> tuple[Path, Path, Path]:
    """A throwaway keypair and a sealed dump + manifest. Synthetic bytes only."""
    import hashlib
    import shutil

    openssl = shutil.which("openssl")
    if openssl is None or not subprocess.run([openssl, "version"], capture_output=True, text=True).stdout.startswith("OpenSSL 3"):
        import pytest

        pytest.skip("needs OpenSSL 3")
    key, cert = tmp_path / "k.pem", tmp_path / "c.pem"
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", str(key), "-out", str(cert),
                    "-days", "90", "-subj", "/CN=restore-test-only"], check=True, capture_output=True)
    plain = b"PGDMP synthetic test bytes"
    src = tmp_path / "plain.bin"
    src.write_bytes(plain)
    dump = tmp_path / "20261027T153021Z.dump.cms"
    subprocess.run([openssl, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(cert),
                    "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256", "-aes-256-gcm",
                    "-in", str(src), "-out", str(dump)], check=True, capture_output=True)
    src.unlink()
    sha = hashlib.sha256(dump.read_bytes()).hexdigest()
    (tmp_path / "20261027T153021Z.json").write_text(json.dumps({
        "sha256": sha,
        "table_counts": {"accounts": 1},
        "encryption": {"plaintext_sha256": plaintext_sha or hashlib.sha256(plain).hexdigest()},
    }))
    nobin = tmp_path / "nobin"
    nobin.mkdir(exist_ok=True)
    marker = tmp_path / "docker-called"
    fake = nobin / "docker"
    fake.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    fake.chmod(0o755)
    return dump, key, marker


def _scratch_env(dump: Path) -> dict[str, str]:
    return {"NMR_RESTORE_SCRATCH": "1", "NMR_RESTORE_DB": "nmr_v2_restore_x",
            "RESTORE_CONFIRM": "nmr_v2_restore_x", "NMR_BACKUP_DUMP": str(dump)}


def test_sealed_dump_needs_the_offline_key_before_any_database_step(tmp_path: Path) -> None:
    dump, _key, marker = _sealed_fixture(tmp_path)
    done = _run(tmp_path, **_scratch_env(dump))
    assert done.returncode != 0
    assert "NMR_BACKUP_KEY" in done.stderr
    assert not marker.exists()


def test_sealed_dump_with_wrong_key_stops_before_any_database_step(tmp_path: Path) -> None:
    dump, _key, marker = _sealed_fixture(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:3072", "-out", str(other / "k.pem")],
                   check=True, capture_output=True)
    done = _run(tmp_path, NMR_BACKUP_KEY=str(other / "k.pem"), **_scratch_env(dump))
    assert done.returncode != 0
    assert "failed to decrypt or authenticate" in done.stderr
    assert not marker.exists()


def test_flipped_ciphertext_byte_fails_restore_before_docker(tmp_path: Path) -> None:
    import hashlib

    dump, key, marker = _sealed_fixture(tmp_path)
    raw = bytearray(dump.read_bytes())
    raw[len(raw) // 2] ^= 0x01
    dump.write_bytes(bytes(raw))
    manifest = tmp_path / "20261027T153021Z.json"
    body = json.loads(manifest.read_text())
    body["sha256"] = hashlib.sha256(dump.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(body))
    done = _run(tmp_path, NMR_BACKUP_KEY=str(key), **_scratch_env(dump))
    assert done.returncode != 0
    assert "failed to decrypt or authenticate" in done.stderr
    assert not marker.exists()


def test_rewritten_manifest_and_forged_dump_fails_restore(tmp_path: Path) -> None:
    import hashlib

    dump, key, marker = _sealed_fixture(tmp_path)
    forged = b"\x30\x80" + b"not a cms dump"
    dump.write_bytes(forged)
    manifest = tmp_path / "20261027T153021Z.json"
    body = json.loads(manifest.read_text())
    body["sha256"] = hashlib.sha256(forged).hexdigest()
    body["encryption"]["plaintext_sha256"] = hashlib.sha256(forged).hexdigest()
    manifest.write_text(json.dumps(body))
    done = _run(tmp_path, NMR_BACKUP_KEY=str(key), **_scratch_env(dump))
    assert done.returncode != 0
    assert "failed to decrypt or authenticate" in done.stderr
    assert not marker.exists()


def test_sealed_dump_plaintext_digest_must_match_manifest(tmp_path: Path) -> None:
    dump, key, marker = _sealed_fixture(tmp_path, plaintext_sha="0" * 64)
    done = _run(tmp_path, NMR_BACKUP_KEY=str(key), **_scratch_env(dump))
    assert done.returncode != 0
    assert "does not match the manifest" in done.stderr
    assert not marker.exists()


def test_sealed_dump_good_key_reaches_the_backup_container_step(tmp_path: Path) -> None:
    dump, key, marker = _sealed_fixture(tmp_path)
    done = _run(tmp_path, NMR_BACKUP_KEY=str(key), **_scratch_env(dump))
    # The fake docker reports the container as not running; reaching it proves
    # decrypt + authenticate + digest all passed first.
    assert "Decrypting and authenticating" in done.stdout
    assert marker.exists()
    assert done.returncode != 0


def test_local_restore_refuses_plaintext_predump_by_default(tmp_path: Path) -> None:
    dump = tmp_path / "20261027T153021Z.dump"
    dump.write_bytes(b"PGDMP not really")
    import hashlib

    (tmp_path / "20261027T153021Z.json").write_text(json.dumps({"sha256": hashlib.sha256(dump.read_bytes()).hexdigest()}))
    done = _run(tmp_path, NMR_RESTORE_VIA="local", RESTORE_CONFIRM="nmr_v2", NMR_BACKUP_DUMP=str(dump))
    assert done.returncode != 0
    assert "NMR_RESTORE_ALLOW_PLAINTEXT_PREDUMP" in done.stderr


def test_hybrid_dump_needs_the_mlkem_seed_and_then_reaches_docker(tmp_path: Path) -> None:
    dump, key, marker = _sealed_fixture(tmp_path)
    cert = tmp_path / "c.pem"
    seed = install_test_recipient_kem(cert)
    recipient = load_recipient(cert)
    wrapped = wrap_cms(
        dump.read_bytes(),
        recipient.pem,
        recipient.der,
        cert.with_name("c.mlkem1024.pub").read_bytes(),
    )
    dump.write_bytes(wrapped)
    manifest = tmp_path / "20261027T153021Z.json"
    body = json.loads(manifest.read_text())
    body["sha256"] = hashlib.sha256(wrapped).hexdigest()
    manifest.write_text(json.dumps(body))
    refused = _run(tmp_path, NMR_BACKUP_KEY=str(key), **_scratch_env(dump))
    assert refused.returncode != 0
    assert "NMR_BACKUP_MLKEM_SEED" in refused.stderr
    assert not marker.exists()
    opened = _run(
        tmp_path,
        NMR_BACKUP_KEY=str(key),
        NMR_BACKUP_MLKEM_SEED=str(seed),
        **_scratch_env(dump),
    )
    assert "Decrypting and authenticating" in opened.stdout
    assert marker.exists()


def test_sealed_detection_is_by_content_not_name(tmp_path: Path) -> None:
    dump, _key, marker = _sealed_fixture(tmp_path)
    renamed = tmp_path / "20261027T153021Z.dump"
    dump.rename(renamed)
    done = _run(tmp_path, **_scratch_env(renamed))
    assert done.returncode != 0
    assert "NMR_BACKUP_KEY" in done.stderr
    assert not marker.exists()
