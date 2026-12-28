"""NMR-348: dump/restore commands prefer the matching client."""

from nmr_backup.client import pg_dump_command, pg_restore_command


def test_host_pg_dump_uses_database_url(monkeypatch) -> None:
    monkeypatch.setattr("nmr_backup.client.container_running", lambda _name: False)
    cmd = pg_dump_command("postgresql://postgres:password@localhost:5433/nmr_v2")
    assert cmd[0] == "/usr/bin/pg_dump"
    assert "--dbname" in cmd
    assert "postgresql://postgres:password@localhost:5433/nmr_v2" in cmd


def test_container_pg_dump_uses_docker_exec(monkeypatch) -> None:
    monkeypatch.setattr("nmr_backup.client.container_running", lambda name: name == "nmr_v2_postgres")
    monkeypatch.setattr("nmr_backup.client.trusted_executable", lambda name: f"/usr/bin/{name}")
    cmd = pg_dump_command("postgresql://postgres:password@localhost:5433/nmr_v2")
    assert cmd[:4] == ["/usr/bin/docker", "exec", "-i", "nmr_v2_postgres"]
    assert "/usr/bin/pg_dump" in cmd
    assert "-d" in cmd
    assert "nmr_v2" in cmd
    assert "--dbname" not in cmd


def test_container_pg_restore_uses_docker_exec(monkeypatch) -> None:
    monkeypatch.setattr("nmr_backup.client.container_running", lambda _name: True)
    monkeypatch.setattr("nmr_backup.client.trusted_executable", lambda name: f"/usr/bin/{name}")
    cmd = pg_restore_command("postgresql://postgres:password@localhost:5433/nmr_v2")
    assert cmd[0] == "/usr/bin/docker"
    assert "/usr/bin/pg_restore" in cmd
    assert "-d" in cmd
    assert "nmr_v2" in cmd
