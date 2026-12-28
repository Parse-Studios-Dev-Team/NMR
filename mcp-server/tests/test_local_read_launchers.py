"""Local mode is one owner stdio launcher. Every other entry ignores the flag."""

from __future__ import annotations

from pathlib import Path

import pytest

import local_read

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_owner_launcher_is_the_only_stdio_unmask() -> None:
    text = _text(ROOT / "bin" / "run-stdio-owner")
    assert text.index("unset NMR_LOCAL_READ") < text.index("export NMR_LOCAL_READ=stdio")
    assert "export NMR_MCP_TRANSPORT=stdio" in text
    assert "export NMR_LOCAL_READ_ENTRY=owner" in text
    assert "NMR_HOUSEHOLD_ACCOUNT_IDS" in text


def test_automation_launcher_unsets_the_flag_after_dotenv() -> None:
    text = _text(ROOT / "bin" / "run-stdio")
    assert text.index('source "$REPO/.env"') < text.index("unset NMR_LOCAL_READ")
    assert "unset NMR_MCP_TRANSPORT" in text
    assert "unset NMR_LOCAL_READ_ENTRY" in text
    assert "export NMR_LOCAL_READ=stdio" not in text
    assert "not a symlink" in text


def test_louis_launchers_ignore_the_flag() -> None:
    gate = _text(ROOT / "bin" / "_louis-gate-env")
    assert gate.index('source "$ENV_FILE"') < gate.index("unset NMR_LOCAL_READ")
    assert "unset NMR_MCP_TRANSPORT" in gate
    assert "unset NMR_LOCAL_READ_ENTRY" in gate
    assert "export NMR_LOCAL_READ" not in gate
    for name in ("run-stdio-louis", "run-stdio-louis-masked"):
        script = _text(ROOT / "bin" / name)
        assert "_louis-gate-env" in script
        assert "export NMR_LOCAL_READ" not in script


def test_coordinator_launcher_ignores_the_flag() -> None:
    text = _text(ROOT / "bin" / "run-stdio-coordinator")
    assert text.index("_privacy-gate-env") < text.index("unset NMR_LOCAL_READ")
    assert "unset NMR_MCP_TRANSPORT" in text
    assert "unset NMR_LOCAL_READ_ENTRY" in text
    assert "export NMR_LOCAL_READ" not in text


def test_docker_image_and_compose_do_not_unmask() -> None:
    image = _text(ROOT / "Dockerfile")
    assert "ENV NMR_MCP_RUNTIME=docker" in image
    assert "NMR_LOCAL_READ=stdio" not in image
    assert 'CMD ["python", "src/server.py"]' in image
    compose = _text(REPO / "docker-compose.yml")
    service = compose.split("mcp-server:", 1)[1].split("volumes:", 1)[0]
    assert "NMR_LOCAL_READ" not in service
    assert "NMR_LOCAL_READ_ENTRY" not in service
    assert "NMR_MCP_TRANSPORT" not in service


def test_hosted_backend_does_not_read_the_local_flag() -> None:
    backend = REPO / "backend" / "app"
    blob = "\n".join(path.read_text(encoding="utf-8") for path in backend.rglob("*.py"))
    assert "NMR_LOCAL_READ" not in blob


def test_server_transport_comes_from_the_environment() -> None:
    source = _text(ROOT / "src" / "server.py")
    assert 'note_transport("stdio")' not in source
    assert "TRANSPORT_ENV" in source


def test_profile_closed_unless_owner_stdio_personal_and_allow_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import personal_mode

    monkeypatch.setattr(personal_mode, "personal_deployment", lambda: True)
    monkeypatch.setenv(local_read.FLAG, "stdio")
    monkeypatch.setenv(local_read.TRANSPORT_ENV, "stdio")
    monkeypatch.setenv(local_read.ENTRY_ENV, local_read.ENTRY_OWNER)
    monkeypatch.setenv(local_read.HOUSEHOLD_IDS_ENV, "21,22")
    monkeypatch.delenv(local_read.RUNTIME_ENV, raising=False)
    local_read.note_transport("stdio")
    assert local_read.profile() == "local"

    monkeypatch.delenv(local_read.ENTRY_ENV, raising=False)
    assert local_read.profile() == "closed"

    monkeypatch.setenv(local_read.ENTRY_ENV, local_read.ENTRY_OWNER)
    monkeypatch.setenv(local_read.RUNTIME_ENV, "docker")
    assert local_read.profile() == "closed"

    monkeypatch.delenv(local_read.RUNTIME_ENV, raising=False)
    monkeypatch.setattr(personal_mode, "personal_deployment", lambda: False)
    assert local_read.profile() == "closed"

    monkeypatch.setattr(personal_mode, "personal_deployment", lambda: True)
    monkeypatch.setenv(local_read.HOUSEHOLD_IDS_ENV, "21,nope")
    assert local_read.household_account_ids() == frozenset()
    assert local_read.profile() == "closed"

    local_read.note_transport("stdio")
    monkeypatch.delenv(local_read.TRANSPORT_ENV, raising=False)
    monkeypatch.setenv(local_read.HOUSEHOLD_IDS_ENV, "21")
    assert local_read.transport_is_stdio() is False
    assert local_read.profile() == "closed"
