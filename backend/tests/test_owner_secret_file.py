"""The owner secret file is a regular 0600 file, written without following links."""

from __future__ import annotations

from pathlib import Path

import os

import pytest
from sqlalchemy.engine import Engine

from app.auth.agent_credentials import ensure_bootstrap_owner_agent

OWNER_FILE_SECRET = "owner-file-secret-value-32-characters!"


def _personal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.delenv("NMR_OWNER_AGENT_SECRET", raising=False)


def test_existing_owner_secret_is_forced_to_mode_0600(
    client, db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    del client
    path = tmp_path / "owner-agent-secret"
    path.write_text(OWNER_FILE_SECRET + "\n", encoding="utf-8")
    path.chmod(0o644)
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET_FILE", str(path))
    _personal(monkeypatch)
    ensure_bootstrap_owner_agent(db)
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.read_text(encoding="utf-8").strip() == OWNER_FILE_SECRET
    assert not path.is_symlink()


def test_owner_secret_write_refuses_a_symlink(
    client, db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    del client
    target = tmp_path / "elsewhere"
    target.write_text("keep-this-target-contents-32chars!!\n", encoding="utf-8")
    link = tmp_path / "owner-agent-secret"
    link.symlink_to(target)
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET_FILE", str(link))
    _personal(monkeypatch)
    with pytest.raises(RuntimeError, match="symlink"):
        ensure_bootstrap_owner_agent(db)
    assert target.read_text(encoding="utf-8").startswith("keep-this-target")
    assert link.is_symlink()


def test_owner_secret_replace_failure_keeps_the_previous_file(
    client, db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    del client
    path = tmp_path / "owner-agent-secret"
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET_FILE", str(path))
    _personal(monkeypatch)

    def _boom(src: object, dst: object) -> None:
        del src, dst
        raise OSError("replace failed")

    monkeypatch.setattr("app.auth.agent_credentials.os.replace", _boom)
    with pytest.raises(OSError, match="replace failed"):
        ensure_bootstrap_owner_agent(db)
    assert not path.exists()
    leftovers = [item.name for item in tmp_path.iterdir() if item.name.endswith(".tmp")]
    assert leftovers == []


def test_rotate_owner_agent_drops_root_before_it_touches_the_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """docker compose exec is root. Rotation must re-exec as appuser first."""
    import os

    import app.rotate_owner_agent as rotate_mod

    def forbid(_engine: object) -> None:
        raise AssertionError("rotation ran as root")

    seen: dict[str, object] = {}

    def execvp(file: str, args: list[str]) -> None:
        seen["file"] = file
        seen["args"] = args
        raise SystemExit(0)

    monkeypatch.setattr(rotate_mod, "rotate_bootstrap_owner_agent", forbid)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "execvp", execvp)
    with pytest.raises(SystemExit):
        rotate_mod.main()
    assert seen["file"] == "setpriv"
    assert "--reuid=appuser" in seen["args"]
    assert "--regid=appuser" in seen["args"]
    root = Path(__file__).resolve().parents[2]
    documented = "docker compose exec -u appuser backend python -m app.rotate_owner_agent"
    assert documented in (root / "README.md").read_text(encoding="utf-8")
    assert documented in (root / "backend" / "app" / "rotate_owner_agent.py").read_text(encoding="utf-8")


def test_owner_secret_refuses_a_symlinked_secrets_directory(
    client, db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    del client
    real = tmp_path / "real-secrets"
    real.mkdir()
    linked = tmp_path / "linked-secrets"
    linked.symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET_FILE", str(linked / "owner-agent-secret"))
    monkeypatch.delenv("NMR_OWNER_AGENT_SECRET", raising=False)
    _personal(monkeypatch)
    with pytest.raises(RuntimeError, match="directory must not be a symlink"):
        ensure_bootstrap_owner_agent(db)
    assert list(real.iterdir()) == []


def test_owner_secret_refuses_a_hard_link_without_changing_the_other_file(
    client, db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    del client
    secret = tmp_path / "owner-agent-secret"
    secret.write_text(OWNER_FILE_SECRET + "\n", encoding="utf-8")
    secret.chmod(0o644)
    other = tmp_path / "other-link"
    os.link(secret, other)
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET_FILE", str(secret))
    monkeypatch.delenv("NMR_OWNER_AGENT_SECRET", raising=False)
    _personal(monkeypatch)
    with pytest.raises(RuntimeError, match="hard link"):
        ensure_bootstrap_owner_agent(db)
    assert secret.stat().st_nlink > 1
    assert other.stat().st_mode & 0o777 == 0o644
    assert secret.stat().st_mode & 0o777 == 0o644


def test_backend_entrypoint_hands_the_secret_dir_to_appuser() -> None:
    root = Path(__file__).resolve().parents[2]
    dockerfile = (root / "backend" / "Dockerfile").read_text(encoding="utf-8")
    entry = (root / "backend" / "entrypoint.sh").read_text(encoding="utf-8")
    assert 'ENTRYPOINT ["/entrypoint.sh"]' in dockerfile
    assert "chown appuser:appuser /run/nmr-owner" in entry
    assert "chmod 0700 /run/nmr-owner" in entry
    assert "exec setpriv --reuid=appuser --regid=appuser --init-groups" in entry
    assert "runuser" not in entry
