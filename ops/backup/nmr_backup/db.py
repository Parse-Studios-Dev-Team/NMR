"""Postgres URL helpers and table counts."""

import re
from urllib.parse import urlparse, urlunparse

import psycopg2
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT

SAFE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def require_ident(name: str) -> str:
    if not SAFE_IDENT.match(name):
        raise ValueError(f"unsafe database name: {name!r}")
    return name


def admin_url(database_url: str) -> str:
    parsed = urlparse(database_url)
    return urlunparse(parsed._replace(path="/postgres"))


def sibling_url(database_url: str, dbname: str) -> str:
    parsed = urlparse(database_url)
    return urlunparse(parsed._replace(path="/" + require_ident(dbname)))


def database_name(database_url: str) -> str:
    return urlparse(database_url).path.lstrip("/")


def connect(database_url: str):
    return psycopg2.connect(database_url)


def recreate_database(database_url: str, dbname: str) -> None:
    ident = require_ident(dbname)
    conn = psycopg2.connect(admin_url(database_url))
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
            cur.execute(f"CREATE DATABASE {ident}")
    finally:
        conn.close()


def drop_database(database_url: str, dbname: str) -> None:
    ident = require_ident(dbname)
    conn = psycopg2.connect(admin_url(database_url))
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


def table_counts(database_url: str) -> dict[str, int]:
    conn = connect(database_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
                ORDER BY table_name
                """
            )
            names = [row[0] for row in cur.fetchall()]
            counts: dict[str, int] = {}
            for name in names:
                ident = require_ident(name)
                cur.execute(f"SELECT count(*) FROM {ident}")
                counts[name] = int(cur.fetchone()[0])
            return counts
    finally:
        conn.close()


def pg_version(database_url: str) -> str:
    conn = connect(database_url)
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW server_version")
            return str(cur.fetchone()[0])
    finally:
        conn.close()
