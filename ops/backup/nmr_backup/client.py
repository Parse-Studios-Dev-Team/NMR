"""Prefer the Postgres container's pg_dump/pg_restore so client and server versions match."""

import os
import subprocess
from urllib.parse import urlparse, unquote

from nmr_backup.runtime_env import subprocess_env, trusted_executable


def _container_name() -> str:
    return (os.environ.get("NMR_POSTGRES_CONTAINER") or "nmr_v2_postgres").strip()


def container_running(name: str) -> bool:
    try:
        docker = trusted_executable("docker")
    except RuntimeError:
        return False
    completed = subprocess.run(
        [docker, "inspect", "-f", "{{.State.Running}}", name],
        check=False,
        capture_output=True,
        text=True,
        env=subprocess_env(),
    )
    return completed.returncode == 0 and completed.stdout.strip() == "true"


def _url_user_db(database_url: str) -> tuple[str, str]:
    parsed = urlparse(database_url)
    user = unquote(parsed.username or "postgres")
    dbname = parsed.path.lstrip("/")
    if not dbname:
        raise ValueError("DATABASE_URL is missing a database name")
    return user, dbname


def pg_dump_command(database_url: str) -> list[str]:
    container = _container_name()
    if container_running(container):
        user, dbname = _url_user_db(database_url)
        return [
            trusted_executable("docker"),
            "exec",
            "-i",
            container,
            "/usr/bin/pg_dump",
            "--format=custom",
            "--no-owner",
            "--no-acl",
            "-U",
            user,
            "-d",
            dbname,
        ]
    try:
        pg_dump = trusted_executable("pg_dump")
    except RuntimeError as exc:
        raise RuntimeError("pg_dump is not on the fixed binary path") from exc
    return [
        pg_dump,
        "--format=custom",
        "--no-owner",
        "--no-acl",
        "--dbname",
        database_url,
    ]


def pg_restore_command(database_url: str) -> list[str]:
    container = _container_name()
    if container_running(container):
        user, dbname = _url_user_db(database_url)
        return [
            trusted_executable("docker"),
            "exec",
            "-i",
            container,
            "/usr/bin/pg_restore",
            "--clean",
            "--if-exists",
            "--no-owner",
            "--no-acl",
            "-U",
            user,
            "-d",
            dbname,
        ]
    try:
        pg_restore = trusted_executable("pg_restore")
    except RuntimeError as exc:
        raise RuntimeError("pg_restore is not on the fixed binary path") from exc
    return [
        pg_restore,
        "--clean",
        "--if-exists",
        "--no-owner",
        "--no-acl",
        "--dbname",
        database_url,
    ]
