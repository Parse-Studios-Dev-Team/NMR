"""Sourced privacy facts for this install.

Status answers whether that protection holds: yes, no, partial, or unknown.
Facts come from settings and from code paths in this repo. A missing signal
stays unknown. This module does not invent encryption, staff limits, or coverage.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import os
import re
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.config import get_settings
from app.domain.cms_verify import (
    BudgetExhausted,
    CmsVerifyError,
    certificate_der,
    file_is_cms_container,
    file_matches_pinned_cert,
    fingerprint,
    new_file_budget,
    pin_fingerprint,
)
from app.domain.embeddings import EmbeddingProviderRefused, check_remote_url, provider_name
from app.domain.generate import DEFAULT_OLLAMA_URL
from app.domain.lan import assess_public_internet, classify_host

STATUS_MEANS = (
    "yes means the protection holds, no means it does not, "
    "partial means only some of it holds, unknown means this install did not show enough to say."
)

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

_KNOWN_EMBEDDINGS = frozenset({"remote", "local-dev", "hash", "ollama", "off"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
# Same allowlist as ollama_url(). This name is the host machine from inside Docker.
_DOCKER_OLLAMA_HOST = "host.docker.internal"


@dataclass(frozen=True)
class PrivacyInputs:
    bind_host: str
    public_url: str | None
    lan_url: str | None
    public_registration_enabled: bool
    backup_age_recipient_set: bool
    rag_generate_off: bool
    embedding_provider: str | None
    embedding_note: str | None
    ollama_host: str | None
    backup_local_sealed: bool = False
    legacy_plaintext_dumps: int = 0
    backup_unclassified: int = 0
    backup_unverifiable: bool = False
    backup_no_dumps: bool = False


def _fact(topic: str, status: str, statement: str, source: str) -> dict[str, str]:
    return {
        "topic": topic,
        "status": status,
        "statement": statement,
        "source": source,
    }


def _https(url: str | None) -> bool:
    return bool(url and url.strip().lower().startswith("https://"))


def _login_fact(inputs: PrivacyInputs) -> dict[str, str]:
    flag = "on" if inputs.public_registration_enabled else "off"
    return _fact(
        "login and auth",
        "yes",
        (
            "Sign-in is required. Passwords are stored as bcrypt hashes, not as plaintext. "
            "The public register route refuses every request, including when "
            f"PUBLIC_REGISTRATION_ENABLED is {flag}. Agent access uses a separate secret."
        ),
        "code:backend/app/routers/auth.py; code:backend/app/auth/password.py; "
        "code:backend/app/routers/agent.py; config:PUBLIC_REGISTRATION_ENABLED",
    )


def _network_fact(inputs: PrivacyInputs, bind_class: str, basis: str, exposed: bool) -> dict[str, str]:
    source = (
        "config:NMR_BIND_HOST; config:NMR_PUBLIC_URL; config:NMR_LAN_URL; "
        "code:backend/app/domain/lan.py"
    )
    bind = (inputs.bind_host or "").strip() or "127.0.0.1"
    if exposed:
        return _fact(
            "network exposure",
            "no",
            (
                "Best-effort check: configuration points at a public host. "
                f"{basis} Sign-in is still required. "
                "This check looks at the bind address and configured URLs only."
            ),
            source,
        )
    if bind_class == "unspecified":
        return _fact(
            "network exposure",
            "partial",
            (
                "Best-effort check: the server listens on all interfaces, so another device "
                "on this network can open it. No configured URL uses a public host, so this "
                "is not reported as on the public internet. A router forward would not show "
                f"up here. {basis} Sign-in is still required."
            ),
            source,
        )
    if bind_class == "private":
        return _fact(
            "network exposure",
            "partial",
            (
                f"Best-effort check: the server binds to {bind}, a private address, so it is "
                "not reported as on the public internet. Devices that can route to that "
                "address may still open it. A tunnel or port-forward outside NMR would not "
                f"show up here. {basis} Sign-in is still required."
            ),
            source,
        )
    if bind_class in {"loopback", "local-name"}:
        return _fact(
            "network exposure",
            "yes",
            (
                f"Best-effort check: the server binds to {bind}, which is this computer only, "
                "and no configured URL uses a public host. This does not detect a tunnel or "
                f"port-forward set up outside NMR. {basis} Sign-in is still required."
            ),
            source,
        )
    return _fact(
        "network exposure",
        "unknown",
        (
            "Best-effort check could not classify the bind address or configured URLs, "
            f"so network exposure is unknown. {basis}"
        ),
        source,
    )


def _transit_fact(inputs: PrivacyInputs) -> dict[str, str]:
    source = "code:backend/app/domain/lan.py; config:NMR_LAN_URL; config:NMR_PUBLIC_URL"
    if _https(inputs.public_url) or _https(inputs.lan_url):
        return _fact(
            "encryption in transit",
            "partial",
            (
                "A configured URL uses https, so that path can be TLS-encrypted by a proxy "
                "in front of NMR. This process does not terminate TLS, and home-network links "
                "are still built as http://. LAN traffic is not TLS-encrypted unless configured."
            ),
            source,
        )
    return _fact(
        "encryption in transit",
        "no",
        (
            "LAN traffic is not TLS-encrypted unless configured. Home-network links are built "
            "as http:// and no configured URL uses https. This process does not terminate TLS."
        ),
        source,
    )


def _database_fact() -> dict[str, str]:
    return _fact(
        "database at rest",
        "no",
        (
            "The database is not encrypted at rest by this software. Rows sit in the Postgres "
            "volume with no application encryption setting. Whether the disk itself is "
            "encrypted is unknown."
        ),
        "docs:docs/ops/database-and-backups.md; code:docker-compose.yml",
    )


def _mention_unclassified(fact: dict[str, str], count: int) -> dict[str, str]:
    if count <= 0:
        return fact
    word = "file" if count == 1 else "files"
    fact["statement"] = fact["statement"].rstrip() + f" {count} backup {word} could not be classified."
    return fact


def _backup_fact(inputs: PrivacyInputs) -> dict[str, str]:
    return _mention_unclassified(_backup_fact_body(inputs), inputs.backup_unclassified)


def _backup_fact_body(inputs: PrivacyInputs) -> dict[str, str]:
    source = (
        "docs:docs/ops/database-and-backups.md; code:ops/backup/nmr_backup/replica.py; "
        "code:ops/backup/nmr_backup/seal.py; code:ops/backup/nmr_backup/retention.py; "
        "config:NMR_BACKUP_RECIPIENT_CERT; config:NMR_BACKUP_AGE_RECIPIENT"
    )
    retention = "Backups keep copies for up to about 12 weeks."
    if inputs.backup_no_dumps and not inputs.backup_local_sealed:
        return _fact("backups", "unknown", "No backup dumps yet. " + retention, source)
    if inputs.backup_unverifiable:
        count = ""
        if inputs.legacy_plaintext_dumps > 0:
            count = (
                f" {inputs.legacy_plaintext_dumps} plaintext backup dumps are in the backup folder."
            )
        return _fact(
            "backups",
            "unknown",
            "Sealed status cannot be verified from this container." + count + " " + retention,
            source,
        )
    if inputs.backup_local_sealed:
        sealed = (
            "New backup dumps are encrypted to a public key while they are written, so no "
            "unencrypted dump is saved; the private key is not kept on this computer. "
        )
        if inputs.legacy_plaintext_dumps > 0:
            return _fact(
                "backups",
                "partial",
                (
                    sealed
                    + f"{inputs.legacy_plaintext_dumps} older local backup dumps from before that "
                    "are unencrypted and stay in backups/local until they are deleted. " + retention
                ),
                source,
            )
        # Any file we could not classify keeps the page off `yes`.
        if inputs.backup_unclassified > 0:
            return _fact("backups", "partial", sealed + retention, source)
        return _fact("backups", "yes", sealed + retention, source)
    if inputs.legacy_plaintext_dumps > 0 and inputs.backup_age_recipient_set:
        return _fact(
            "backups",
            "partial",
            (
                "Local backup dumps are unencrypted. An age-encrypted copy is written for the "
                "iCloud folder because NMR_BACKUP_AGE_RECIPIENT is set. " + retention
            ),
            source,
        )
    if inputs.legacy_plaintext_dumps > 0:
        return _fact(
            "backups",
            "no",
            (
                "Local backup dumps are unencrypted. The age-encrypted iCloud copy is skipped "
                "because NMR_BACKUP_AGE_RECIPIENT is not set. " + retention
            ),
            source,
        )
    return _fact("backups", "unknown", "No backup dumps yet. " + retention, source)


def _staff_fact() -> dict[str, str]:
    return _fact(
        "staff access to raw data",
        "partial",
        (
            "A login that is not linked to an account gets 403 on that account. An admin can "
            "link any account to a user, including themselves, without a separate owner "
            "approval. Anyone who can log in to Postgres can read the raw rows."
        ),
        "code:backend/app/utils/account_access.py; code:backend/app/routers/admin.py; "
        "code:backend/app/auth/roles.py",
    )


def _embedding_sentence(inputs: PrivacyInputs) -> str:
    provider = inputs.embedding_provider
    if provider == "hash":
        return "Category embeddings are the local hash fallback, which does not call an outside model."
    if provider == "off":
        return "Category embeddings are off."
    if provider == "local-dev":
        return (
            "Category embeddings can load a local model for dev tests. "
            "That is refused when ENVIRONMENT is production."
        )
    if provider == "remote":
        return (
            "Category embeddings post to the configured NMR embedding service and refuse "
            "a list of outside AI hosts."
        )
    if provider == "ollama":
        return (
            "Category embeddings post to local Ollama (nomic-embed-text unless "
            "NMR_OLLAMA_EMBED_MODEL is set) and refuse outside AI hosts."
        )
    if inputs.embedding_note:
        return f"The embedding provider is unknown ({inputs.embedding_note})."
    return "The embedding provider is unknown."


def _generate_sentence(inputs: PrivacyInputs) -> str:
    if inputs.rag_generate_off:
        return "Local category generation is off (NMR_RAG_GENERATE=off)."
    host = (inputs.ollama_host or "").strip().lower().rstrip(".")
    if host in _LOOPBACK_HOSTS:
        return (
            "When local category generation is on, prompts to Ollama on this computer can "
            "have long digit runs scrubbed. That scrub does not apply to the connected agent."
        )
    if host == _DOCKER_OLLAMA_HOST:
        return (
            "When local category generation is on, prompts go to Ollama at "
            "host.docker.internal, which is this computer from inside Docker, "
            "not another machine. Long digit runs on that path can be scrubbed. "
            "That scrub does not apply to the connected agent."
        )
    if not host or host == "unknown":
        return (
            "Local category generation is on, and the Ollama host is unknown. "
            "A scrub on that path would not apply to the connected agent."
        )
    return (
        f"When local category generation is on, prompts go to Ollama at {host}. "
        "That host is not this computer. Digit runs on that path can be scrubbed. "
        "That scrub does not apply to the connected agent."
    )


def _ai_fact(inputs: PrivacyInputs) -> dict[str, str]:
    statement = (
        "The connected agent's model provider sees raw tool outputs, including payees and "
        "amounts. NMR does not scrub those tool results. "
        + _embedding_sentence(inputs)
        + " "
        + _generate_sentence(inputs)
    )
    return _fact(
        "AI providers",
        "no",
        statement,
        "code:mcp-server/src/tools.py; code:backend/app/domain/egress_mask.py; "
        "code:backend/app/domain/embeddings.py; config:NMR_RAG_GENERATE; "
        "config:NMR_EMBEDDING_PROVIDER",
    )


def _deletion_fact() -> dict[str, str]:
    return _fact(
        "deletion and retention",
        "partial",
        (
            "There is no endpoint that deletes a client and all of their books. Individual "
            "ledger rows can be deleted. Backup copies can remain for up to about 12 weeks "
            "after that, so a delete here does not erase the backups."
        ),
        "code:backend/app/routers/accounts.py; code:backend/app/routers/ledger.py; "
        "docs:docs/ops/database-and-backups.md",
    )


def _plain_summary(facts: list[dict[str, str]]) -> str:
    """Short owner sentences. They restate the fact statuses and add no protection."""
    by_topic = {fact["topic"]: fact for fact in facts}
    network = by_topic["network exposure"]["status"]
    if network == "yes":
        network_sentence = (
            "This check sees the server on this computer only, not on the public internet."
        )
    elif network == "unknown":
        network_sentence = "This check could not tell whether the books are on the public internet."
    else:
        network_sentence = (
            "This check does not see the books on the public internet, but other devices "
            "on the network may still open the server."
        )
    transit = by_topic["encryption in transit"]["status"]
    if transit == "partial":
        transit_sentence = (
            "One configured address uses https. This app does not encrypt the home-network link itself."
        )
    else:
        transit_sentence = "Traffic on the home network is not encrypted unless you set that up."
    backups = by_topic["backups"]["status"]
    backup_statement = by_topic["backups"]["statement"]
    if "No backup dumps yet" in backup_statement:
        backup_sentence = "No backup dumps yet."
    elif "Sealed status cannot be verified from this container" in backup_statement:
        backup_sentence = "Sealed status cannot be verified from this container."
    elif backups == "yes":
        backup_sentence = (
            "Backup copies are encrypted to a key that is not kept on this computer, and they "
            "are kept for about 12 weeks."
        )
    elif backups == "partial" and backup_statement.startswith("New backup dumps are encrypted"):
        backup_sentence = (
            "New backup copies are encrypted to a key that is not kept on this computer. Older "
            "copies made before that are not encrypted and stay until they are deleted."
        )
    elif backups == "partial":
        backup_sentence = (
            "One backup copy is encrypted. The local backup file is not, and copies are kept "
            "for about 12 weeks."
        )
    else:
        backup_sentence = (
            "Backup copies on this computer are not encrypted, and they are kept for about 12 weeks."
        )
    sentences = [
        "You have to sign in before anyone can open these books.",
        network_sentence,
        transit_sentence,
        "The database is not encrypted by this app. Whether the disk is encrypted is unknown.",
        backup_sentence,
        "An admin can open an account without a separate approval. Anyone who can log in to the database can read the rows.",
        (
            "The connected agent's model provider sees raw payees and amounts. "
            "This app does not scrub those tool results before they go to the agent."
        ),
        "Deleting a row here does not erase backup copies.",
    ]
    return " ".join(sentences)


def build_privacy_status(inputs: PrivacyInputs) -> dict[str, Any]:
    internet = assess_public_internet(
        bind_host=inputs.bind_host,
        urls=[inputs.public_url, inputs.lan_url],
    )
    bind_class = classify_host((inputs.bind_host or "").strip() or "127.0.0.1")
    facts = [
        _login_fact(inputs),
        _network_fact(inputs, bind_class, internet.basis, internet.exposed),
        _transit_fact(inputs),
        _database_fact(),
        _backup_fact(inputs),
        _staff_fact(),
        _ai_fact(inputs),
        _deletion_fact(),
    ]
    return {
        "facts": facts,
        "public_internet": internet.exposed,
        "public_internet_check": internet.check,
        "public_internet_basis": internet.basis,
        "status_means": STATUS_MEANS,
        "plain_summary": _plain_summary(facts),
    }


def _ollama_host() -> str:
    raw = (os.environ.get("NMR_OLLAMA_URL") or DEFAULT_OLLAMA_URL).strip()
    return urlparse(raw).hostname or "unknown"


def _embedding_from_env() -> tuple[str | None, str | None]:
    try:
        name = provider_name()
    except EmbeddingProviderRefused:
        return None, "could not be read"
    if name not in _KNOWN_EMBEDDINGS:
        return None, "could not be read"
    if name == "remote":
        url = (os.environ.get("NMR_EMBEDDING_URL") or "").strip()
        try:
            check_remote_url(url)
        except EmbeddingProviderRefused:
            return None, "the configured embedding host was refused"
    return name, None


_DUMP_PREFIX = 131072
_BOOKKEEPING_LIMIT = 1024 * 1024
# 48h / 30 daily / 12 weekly at a 3h interval is about 51 seals, plus a
# manifest each, plus margin. 60 seals in a test stay under this. 500 junk
# files and 100,000 tiny files do not.
PAGE_FILE_LIMIT = 256
# Empty directories, FIFOs, and symlinks are not files. They still have to
# stop. Past this many, the page is unknown rather than yes.
PAGE_NOISE_LIMIT = 256
PAGE_DEPTH_LIMIT = 8
PAGE_WALL_SECONDS = 20.0
# Bytes the parsers actually read in one request, not the size of the files.
# A seal is a header, a short ciphertext sample, and a trailer, so a
# multi-megabyte seal costs a few kilobytes. 32 MiB still stops a walk that
# reads real ciphertext. One junk file stays under the chunk caps so it is
# unclassified rather than aborting the page.
PAGE_BYTE_CAP = 32 * 1024 * 1024
# A seal at the write-path chunk cap is parsed twice (classify, then the pin
# match): about 1,000,000 chunks. 1,200,000 covers that. A third full walk stops the request.
PAGE_CHUNK_CAP = 1_200_000
PAGE_NODE_CAP = 16_384
SCAN_CONCURRENCY = 2
SEALING_CACHE_SECONDS = 2.0
_DS_STORE_MAGIC = b"\x00\x00\x00\x01Bud1"
_DS_STORE_LIMIT = 1024 * 1024
_AGE_MAGIC = b"age-encryption.org/v1"
_AGE_HEADER_LIMIT = 64 * 1024
_AGE_REPLICA_LIMIT = 1024 * 1024 * 1024
_B64 = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=")
_BACKUP_ID = re.compile(r"^\d{8}T\d{6}Z$")
_STATUS_SCHEMA = "nmr.backup.status.v1"
_MANIFEST_SCHEMA = "nmr.backup.v1"
_SEALED_RECORD_KEYS = {
    "dump_sha256",
    "recipient_spki_sha256",
    "sole_recipient",
    "plaintext_was_pgdmp",
    "cert_sha256",
}
_COMPRESSION_MAGIC = (
    b"\x1f\x8b",  # gzip
    b"\xfd7zXZ\x00",  # xz
    b"BZh",  # bzip2
    b"\x28\xb5\x2f\xfd",  # zstd
    b"\x04\x22\x4d\x18",  # lz4 frame
    b"PK\x03\x04",  # zip
    b"PK\x05\x06",
    b"7z\xbc\xaf'\x1c",  # 7z
    b"\xff\x06\x00\x00sNaPpY",  # snappy frame
)
_SQL_MARKERS = (
    b"PostgreSQL database dump",
    b"PostgreSQL database cluster dump",
    b"INSERT ",
    b"CREATE TABLE",
    b"COPY ",
    b"\\connect",
    b"pg_dumpall",
)


def _latest_sealed_dump(backup_root: Path) -> Path | None:
    """Newest ``.dump.cms`` in ``local``. A symlink at ``local`` is not followed."""
    local = backup_root / "local"
    if local.is_symlink() or not local.is_dir():
        return None
    try:
        fd = os.open(local, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None
    names: list[str] = []
    try:
        with os.scandir(fd) as iterator:
            for entry in iterator:
                try:
                    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    return None
                if entry.name.endswith(".dump.cms"):
                    names.append(entry.name)
    except OSError:
        return None
    finally:
        os.close(fd)
    if not names:
        return None
    return local / max(names)


def _is_zlib(data: bytes) -> bool:
    if len(data) < 2 or data[0] != 0x78:
        return False
    return (data[0] * 256 + data[1]) % 31 == 0


def _is_plaintext_dump(data: bytes) -> bool:
    """True for a dump-candidate, including padding, compression, or SQL text.

    A file that opens ``30 80`` is a CMS value. Trailing bytes on that value
    are rejected by the end-at-file-end rule, not called a plaintext dump.
    Any other file is a dump when it carries ``PGDMP`` in the first 128KiB,
    a SQL banner or statement, pg_dumpall, base64 of ``PGDMP``, or a
    compressed frame (gzip, xz, bzip2, zstd, zlib, lz4, zip, 7z, snappy).
    The name is not consulted.
    """
    if data.startswith(b"\x30\x80"):
        return False
    if data.startswith((b"PGDMP",) + _COMPRESSION_MAGIC) or _is_zlib(data):
        return True
    window = data[:_DUMP_PREFIX]
    if b"PGDMP" in window or window.startswith(b"UEdETV"):
        return True
    head = data[:8192]
    if any(marker in head for marker in _SQL_MARKERS):
        return True
    return False


def _is_unclassified_dump_candidate(data: bytes) -> bool:
    """A file we could not accept as CMS that still carries a dump.

    A value that opens ``30 80`` is not a padded custom dump, so
    ``_is_plaintext_dump`` ignores it. When that value is not a seal, a dump
    magic in the scanned window is still a dump-candidate.
    """
    if _is_plaintext_dump(data):
        return True
    if not data.startswith(b"\x30\x80"):
        return False
    window = data[:_DUMP_PREFIX]
    if b"PGDMP" in window or b"UEdETV" in window[:64]:
        return True
    if any(marker in window[:8192] for marker in _SQL_MARKERS):
        return True
    head = window[:16]
    if head.startswith(_COMPRESSION_MAGIC) or _is_zlib(head):
        return True
    return False


class PageLimited(Exception):
    """The request ran out of files, bytes, parse work, or wall-clock. The page is unknown."""


class BookkeepingRejected(Exception):
    """A sidecar bookkeeping path was not a small regular file. The page is unknown."""


class ListingError(Exception):
    """A directory under the backup root could not be listed. The page is unknown."""


class PageBudget:
    """File count, bytes read, parse work, and wall clock for one request.

    The deadline is checked before and during each file, not only while the
    names are being listed. Parsers receive the time still left.
    """

    def __init__(self) -> None:
        self.started = time.monotonic()
        self.deadline = self.started + PAGE_WALL_SECONDS
        self.files = 0
        self.noise = 0
        self.bytes_read = 0
        self.chunks = 0
        self.nodes = 0
        self.seen: set[tuple[int, int]] = set()

    def check(self) -> None:
        if self.files > PAGE_FILE_LIMIT:
            raise PageLimited("too many files")
        if time.monotonic() > self.deadline:
            raise PageLimited("too slow")
        if self.bytes_read > PAGE_BYTE_CAP:
            raise PageLimited("too many bytes")
        if self.chunks > PAGE_CHUNK_CAP or self.nodes > PAGE_NODE_CAP:
            raise PageLimited("too much parse work")

    def observe_file(self) -> None:
        self.files += 1
        self.check()

    def observe_noise(self) -> None:
        """Count a directory, FIFO, or symlink that is not already a file."""
        self.noise += 1
        if self.noise > PAGE_NOISE_LIMIT:
            raise PageLimited("too many entries")
        self.check()

    def note_bytes(self, count: int) -> None:
        if count:
            self.bytes_read += count
        self.check()

    def note_chunks(self, count: int) -> None:
        self.chunks += count
        self.check()

    def note_nodes(self, count: int) -> None:
        self.nodes += count
        self.check()

    def remember(self, device: int, inode: int) -> bool:
        """False when this inode was already queued, so a hardlink is not parsed again."""
        key = (device, inode)
        if key in self.seen:
            return False
        self.seen.add(key)
        return True


_PAGE: contextvars.ContextVar[PageBudget | None] = contextvars.ContextVar(
    "nmr_backup_page", default=None
)
# Unit tests call the scan directly and change parser limits between calls.
# The HTTP path turns this on so an unchanged folder can reuse a verdict.
_USE_CACHE: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "nmr_seal_cache", default=False
)


def _read_regular(path: Path, limit: int, *, reject_oversize: bool) -> tuple[str, bytes]:
    """``(missing|rejected|ok, bytes)`` from one ``O_NOFOLLOW|O_NONBLOCK`` open.

    ``fstat`` on that fd has to be a regular file. A FIFO, a symlink, or any
    other node is rejected and not read. At most ``limit`` bytes are read.
    When ``reject_oversize`` is set, a larger ``st_size`` is rejected before
    the read. This is the only reader for sidecar bookkeeping and for the
    recipient certificate. The active request budget, when one is set, is
    checked first and counts the bytes.
    """
    page = _PAGE.get()
    if page is not None:
        page.check()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return "missing", b""
    except OSError:
        return "rejected", b""
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return "rejected", b""
        if reject_oversize and info.st_size > limit:
            return "rejected", b""
        chunks: list[bytes] = []
        remaining = limit
        while remaining > 0:
            try:
                block = os.read(fd, min(remaining, 65536))
            except OSError:
                return "rejected", b""
            if not block:
                break
            chunks.append(block)
            remaining -= len(block)
        raw = b"".join(chunks)
        if page is not None:
            page.note_bytes(len(raw))
        return "ok", raw
    except (OSError, MemoryError):
        return "rejected", b""
    finally:
        os.close(fd)


def _read_bookkeeping(path: Path) -> str | None:
    """UTF-8 text of one sidecar file, or None when it is not a small regular file."""
    kind, raw = _read_regular(path, _BOOKKEEPING_LIMIT, reject_oversize=True)
    if kind != "ok":
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        return None


def _json_object(path: Path) -> dict[str, Any] | None:
    text = _read_bookkeeping(path)
    if text is None:
        return None
    try:
        loaded = json.loads(text)
    except (ValueError, RecursionError, MemoryError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _bookkeeping_name(backup_root: Path, path: Path) -> bool:
    """True when the name is one the sidecar writes, ignoring the body."""
    try:
        relative = path.relative_to(backup_root)
    except ValueError:
        return False
    name = path.name
    if len(relative.parts) == 1 and name in {
        "status.json",
        "pin-state.json",
        "CURRENT",
        "backup.lock",
        "sealed.json",
    }:
        return True
    stem = name[:-5] if name.endswith(".json") else ""
    return _BACKUP_ID.fullmatch(stem) is not None


def _reject_bad_bookkeeping(path: Path) -> None:
    """Open through the one reader. A non-regular or oversized node fails the page."""
    kind, _raw = _read_regular(path, _BOOKKEEPING_LIMIT, reject_oversize=True)
    if kind == "rejected":
        raise BookkeepingRejected(path.name)


def _is_sidecar_bookkeeping(backup_root: Path, path: Path) -> bool:
    """True for a sidecar file whose name and body match what this sidecar writes.

    A matching name with any other bytes still has to be classified. ``sealed.json``
    is included because a successful run writes it beside the manifests.
    """
    try:
        relative = path.relative_to(backup_root)
    except ValueError:
        return False
    name = path.name
    if len(relative.parts) == 1:
        if name == "status.json":
            body = _json_object(path)
            return body is not None and body.get("schema") == _STATUS_SCHEMA
        if name == "pin-state.json":
            body = _json_object(path)
            if body is None or not {"pin_reason", "consecutive_failures"} <= body.keys():
                return False
            reason = body.get("pin_reason")
            count = body.get("consecutive_failures")
            return (reason is None or isinstance(reason, str)) and isinstance(count, int)
        if name == "CURRENT":
            text = _read_bookkeeping(path)
            if text is None:
                return False
            return _BACKUP_ID.fullmatch(text.strip()) is not None and text.strip() == text.rstrip("\n")
        if name == "backup.lock":
            kind, raw = _read_regular(path, _BOOKKEEPING_LIMIT, reject_oversize=True)
            return kind == "ok" and raw == b""
        if name == "sealed.json":
            body = _json_object(path)
            return body is not None and _SEALED_RECORD_KEYS <= body.keys()
    stem = name[:-5] if name.endswith(".json") else ""
    if not _BACKUP_ID.fullmatch(stem):
        return False
    body = _json_object(path)
    return body is not None and body.get("schema") == _MANIFEST_SCHEMA and body.get("id") == stem


def _u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 4], "big")


def _finder_covered(data: bytes) -> list[tuple[int, int]] | None:
    """Byte ranges a Bud1 store actually parses, or None when it does not fit.

    The header, the allocator, and each block the allocator names are covered.
    Bytes outside those ranges are not part of the store.
    """
    if len(data) > _DS_STORE_LIMIT or len(data) < 36:
        return None
    if data[:4] != b"\x00\x00\x00\x01" or data[4:8] != b"Bud1":
        return None
    offset = _u32(data, 8)
    size = _u32(data, 12)
    offset2 = _u32(data, 16)
    if offset != offset2 or size < 8:
        return None
    alloc_at = offset + 4
    if alloc_at < 36 or alloc_at + size > len(data):
        return None
    count = _u32(data, alloc_at)
    if count > 4096:
        return None
    table = (count + 255) & ~255
    if 8 + table * 4 > size:
        return None
    covered = [(0, 36), (alloc_at, alloc_at + size)]
    for index in range(count):
        addr = _u32(data, alloc_at + 8 + index * 4)
        if addr == 0:
            continue
        width = addr & 0x1F
        block_at = (addr & ~0x1F) + 4
        block_end = block_at + (1 << width)
        if block_at < 4 or block_end > len(data):
            return None
        covered.append((block_at, block_end))
    return covered


def _finder_unparsed(data: bytes) -> bytes | None:
    """Bytes the Bud1 parse does not cover. None when ``data`` is not a store."""
    covered = _finder_covered(data)
    if covered is None:
        return None
    gaps: list[bytes] = []
    cursor = 0
    for start, end in sorted(covered):
        if start > cursor:
            gaps.append(data[cursor:start])
        cursor = max(cursor, end)
    if cursor < len(data):
        gaps.append(data[cursor:])
    return b"".join(gaps)


def _region_has_dump(data: bytes) -> bool:
    """True when unparsed bytes carry a dump marker anywhere, not only in 128 KiB."""
    if b"PGDMP" in data or b"UEdETV" in data:
        return True
    for magic in _COMPRESSION_MAGIC:
        if magic in data:
            return True
    body = data.lstrip(b"\x00")
    if body.startswith(_COMPRESSION_MAGIC) or _is_zlib(body):
        return True
    return any(marker in data for marker in _SQL_MARKERS)


def _finder_ds_store(data: bytes) -> bool:
    """True when ``data`` is a Bud1 store whose allocator fits in the file.

    A magic prefix is not enough. The two root offsets have to match, and the
    allocator block plus each block it names have to lie inside the file.
    """
    return _finder_covered(data) is not None


def _b64_token(token: bytes) -> bool:
    return 16 <= len(token) <= 128 and all(byte in _B64 for byte in token)


def _age_type(kind: bytes) -> bool:
    if not kind or len(kind) > 32 or not kind[:1].isalnum():
        return False
    return all(chr(byte).isalnum() or byte == ord("-") for byte in kind)


def _age_payload_offset(data: bytes) -> int | None:
    """Index of the first payload byte of a complete age header, or None."""
    limit = min(len(data), _AGE_HEADER_LIMIT)
    if not data.startswith(b"age-encryption.org/v1\n"):
        return None
    lines: list[bytes] = []
    pos = 0
    while pos < limit:
        newline = data.find(b"\n", pos, limit)
        if newline < 0:
            return None
        lines.append(data[pos:newline])
        pos = newline + 1
        if lines[-1].startswith(b"---"):
            break
    else:
        return None
    if len(lines) < 3 or lines[0] != b"age-encryption.org/v1":
        return None
    mac = lines[-1]
    if not mac.startswith(b"--- ") or not _b64_token(mac[4:]):
        return None
    body = lines[1:-1]
    index = 0
    saw = False
    while index < len(body):
        header = body[index]
        if not header.startswith(b"-> "):
            return None
        kind = header[3:].split(b" ")[0]
        if not _age_type(kind):
            return None
        index += 1
        blobs = 0
        while index < len(body) and not body[index].startswith(b"-> "):
            if not _b64_token(body[index]):
                return None
            blobs += 1
            index += 1
        if blobs < 1:
            return None
        saw = True
    if not saw:
        return None
    return pos


def _ciphertext_sample(sample: bytes) -> bool:
    """True when a short payload looks like ciphertext rather than text."""
    if len(sample) < 32:
        return False
    window = sample[:64]
    printable = sum(byte in (9, 10, 13) or 32 <= byte <= 126 for byte in window)
    if printable * 10 >= len(window) * 9:
        return False
    return len(set(window)) >= 20


def _age_replica(data: bytes, size: int) -> bool:
    """Full age header plus a high-entropy payload sample, within the size cap."""
    if size > _AGE_REPLICA_LIMIT or size < 32:
        return False
    payload_at = _age_payload_offset(data)
    if payload_at is None:
        return False
    return _ciphertext_sample(data[payload_at : payload_at + 64])


def _is_expected_noise(backup_root: Path, path: Path, prefix: bytes, size: int) -> bool:
    """A real Finder store, or an age replica under ``icloud``.

    The plaintext classifier has already run. A magic prefix is not enough,
    and the name is not enough either. An age file outside ``icloud`` is not
    a replica this compose file creates.
    """
    if size <= _DS_STORE_LIMIT and prefix.startswith(_DS_STORE_MAGIC):
        blob = prefix if len(prefix) >= size else _read_prefix(path, size)
        if blob is not None and len(blob) >= size:
            extra = _finder_unparsed(blob[:size])
            # Zero padding outside the structure is still a Finder store.
            # Any other unparsed byte is not noise.
            if extra is not None and not extra.strip(b"\x00"):
                return True
    try:
        relative = path.relative_to(backup_root)
    except ValueError:
        return False
    if not relative.parts or relative.parts[0] != "icloud" or not prefix.startswith(_AGE_MAGIC):
        return False
    return _age_replica(prefix, size)


def _dump_like_name(name: str) -> bool:
    """True when a symlink's own name looks like a dump. The target is not read."""
    lowered = name.lower()
    if ".dump" in lowered:
        return True
    return lowered.endswith((".sql", ".backup", ".fc", ".cms", ".age"))


def _list_backup_files(
    backup_root: Path, page: PageBudget
) -> tuple[list[tuple[Path, int]], list[Path], tuple]:
    """Regular files under ``backup_root``, plus the fingerprint of this walk.

    One iterative ``os.scandir``. No recursion. Stops at the file cap, at
    depth 8, or at the request deadline, and that stop fails the page.
    Hardlinks share one inode and are queued once. Each name still counts
    toward the file cap. Symlinks are not followed. A symlink whose name
    looks like a dump is returned unclassified.
    """
    listed: list[tuple[Path, int]] = []
    links: list[Path] = []
    rows: list[tuple] = []
    stack: list[tuple[Path, int]] = [(backup_root, 0)]
    while stack:
        page.check()
        current, depth = stack.pop()
        try:
            fd = os.open(current, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as exc:
            raise ListingError(str(current)) from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISDIR(info.st_mode):
                raise ListingError(str(current))
            with os.scandir(fd) as iterator:
                for entry in iterator:
                    page.check()
                    path = current / entry.name
                    try:
                        relative = str(path.relative_to(backup_root))
                        if entry.is_symlink():
                            rows.append((relative, "link"))
                            if _bookkeeping_name(backup_root, path):
                                _reject_bad_bookkeeping(path)
                            elif _dump_like_name(entry.name):
                                page.observe_file()
                                links.append(path)
                            else:
                                page.observe_noise()
                            continue
                        st = entry.stat(follow_symlinks=False)
                    except OSError as exc:
                        raise ListingError(entry.path) from exc
                    rows.append((relative, st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev))
                    if stat.S_ISDIR(st.st_mode):
                        if depth + 1 > PAGE_DEPTH_LIMIT:
                            raise PageLimited("too deep")
                        page.observe_noise()
                        stack.append((path, depth + 1))
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        if _bookkeeping_name(backup_root, path):
                            _reject_bad_bookkeeping(path)
                        page.observe_noise()
                        continue
                    page.observe_file()
                    if not page.remember(st.st_dev, st.st_ino):
                        continue
                    listed.append((path, st.st_size))
        except (ListingError, PageLimited, BookkeepingRejected):
            raise
        except OSError as exc:
            raise ListingError(str(current)) from exc
        finally:
            os.close(fd)
    return listed, links, tuple(sorted(rows, key=lambda row: row[0]))


def _read_prefix(path: Path, size: int) -> bytes | None:
    kind, raw = _read_regular(path, size, reject_oversize=False)
    if kind != "ok":
        return None
    return raw


def _classify_listed(
    backup_root: Path,
    page: PageBudget,
    listed: list[tuple[Path, int]],
    links: list[Path],
) -> tuple[list[Path], list[Path]]:
    """``(plaintext dumps, unclassifiable files)`` for one capped walk.

    A CMS ciphertext is neither. A file the parser will not accept is
    unclassifiable. The name, including hidden names, ``.dump.age``, and
    partials, is not consulted, except a symlink: that is not opened, and a
    dump-like name is unclassifiable. Plaintext is classified before a
    Finder store or an age replica is excluded.
    """
    plaintext: list[Path] = []
    unclassified = list(links)
    for path, size in listed:
        page.check()
        try:
            if _is_sidecar_bookkeeping(backup_root, path):
                continue
            sealed = file_is_cms_container(path, new_file_budget(page))
        except BudgetExhausted:
            unclassified.append(path)
            continue
        except (CmsVerifyError, OSError, MemoryError, RecursionError, ValueError, OverflowError):
            unclassified.append(path)
            continue
        if sealed:
            continue
        prefix = _read_prefix(path, min(size, _DUMP_PREFIX))
        if prefix is None:
            unclassified.append(path)
            continue
        if _is_plaintext_dump(prefix):
            plaintext.append(path)
            continue
        if size <= _DS_STORE_LIMIT and prefix.startswith(_DS_STORE_MAGIC):
            blob = prefix if len(prefix) >= size else _read_prefix(path, size)
            if blob is None or len(blob) < size:
                unclassified.append(path)
                continue
            # Plaintext is judged on the whole store, including bytes the
            # allocator covers. The Finder exemption runs only after that.
            if _region_has_dump(blob[:size]) or _is_plaintext_dump(blob[:size]):
                plaintext.append(path)
                continue
            extra = _finder_unparsed(blob[:size])
            if extra is not None:
                # The structure is real. Anything outside it is judged here,
                # including bytes past the first 128 KiB. A dump marker is a
                # dump. Any other unparsed byte fails the page closed.
                if _region_has_dump(extra):
                    plaintext.append(path)
                    continue
                if extra.strip(b"\x00"):
                    raise PageLimited("unparsed finder store")
                continue
        if _is_expected_noise(backup_root, path, prefix, size):
            continue
        unclassified.append(path)
    return plaintext, unclassified


def _pin_failure_blocks(backup_root: Path, payload: dict[str, Any]) -> bool:
    """A recorded pin failure blocks until a clean pin check clears it.

    The clear is ``pin_reason`` null in the sidecar's status and pin-state,
    written after a successful pinned seal. A dump filename or timestamp does
    not clear it.
    """
    return _saved_pin_reason(backup_root, payload) is not None


def _saved_pin_reason(backup_root: Path, status_payload: dict[str, Any]) -> str | None:
    """Pin failure from status.json or from pin-state.json. Either one is enough."""
    reason = status_payload.get("pin_reason")
    try:
        text = _read_bookkeeping(backup_root / "pin-state.json")
        state = json.loads(text) if text is not None else None
    except (ValueError, RecursionError, MemoryError):
        state = None
    if isinstance(state, dict) and state.get("pin_reason"):
        return str(state["pin_reason"])
    if reason:
        return str(reason)
    return None


# The read-only mount of the root-owned pin, then the same file on the Mac.
# A path from the API process environment is not consulted: .env is writable
# by the agent user. sealed.json is not consulted either.
_PIN_PATHS = (
    Path("/run/nmr-backup-pin/backup-recipient.sha256"),
    Path("/Library/Application Support/ParseCI/backup-recipient.sha256"),
)
_CERT_PATHS = (Path("/run/nmr-backup-recipient/recipient.pem"),)


def pin_owner_uid(info: os.stat_result) -> int:
    """Owner of the pin from the ``fstat`` of the fd that was opened."""
    return info.st_uid


def _pin_state_kind(backup_root: Path) -> str:
    """``ok``, ``missing``, or ``unparseable``. A recorded failure is still ``ok`` here.

    A FIFO or a symlink is unparseable, not missing: missing is only ENOENT.
    """
    path = backup_root / "pin-state.json"
    kind, raw = _read_regular(path, _BOOKKEEPING_LIMIT, reject_oversize=True)
    if kind == "missing":
        return "missing"
    if kind != "ok":
        return "unparseable"
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return "unparseable"
    try:
        loaded = json.loads(text)
    except (ValueError, RecursionError, MemoryError):
        return "unparseable"
    if not isinstance(loaded, dict):
        return "unparseable"
    return "ok"


def _read_pin_file(path: Path) -> tuple[str, str | None]:
    """``(ok|missing|rejected, fingerprint)`` from one ``O_NOFOLLOW`` open.

    Mode and owner come from ``fstat`` on that fd. A symlink is rejected
    instead of followed.
    """
    parent = path.parent
    try:
        parent_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return "missing", None
    except OSError:
        return "rejected", None
    try:
        parent_info = os.fstat(parent_fd)
    finally:
        os.close(parent_fd)
    if pin_owner_uid(parent_info) != 0 or stat.S_IMODE(parent_info.st_mode) & 0o022:
        return "rejected", None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return "missing", None
    except OSError:
        return "rejected", None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return "rejected", None
        if pin_owner_uid(info) != 0 or stat.S_IMODE(info.st_mode) & 0o022:
            return "rejected", None
        raw = os.read(fd, 4096)
    finally:
        os.close(fd)
    try:
        return "ok", pin_fingerprint(raw.decode("utf-8"))
    except (UnicodeDecodeError, CmsVerifyError):
        return "rejected", None


def _trusted_pin_fingerprint() -> str | None:
    for path in _PIN_PATHS:
        kind, value = _read_pin_file(path)
        if kind == "ok":
            return value
        if kind == "rejected":
            return None
    return None


def _pinned_certificate(pin: str) -> tuple[bytes | None, bool]:
    """``(der, unreadable)``. Missing, symlink, FIFO, or not a certificate is unreadable.

    The open is the bookkeeping reader: ``O_NOFOLLOW|O_NONBLOCK`` and ``fstat``.
    """
    for path in _CERT_PATHS:
        kind, raw = _read_regular(path, 1_000_000, reject_oversize=True)
        if kind == "missing":
            continue
        if kind != "ok":
            return None, True
        try:
            der = certificate_der(raw)
        except CmsVerifyError:
            return None, True
        if fingerprint(der) != pin:
            return None, False
        return der, False
    return None, True


def _backup_sealing(status_path: str) -> tuple[str, int, int]:
    """``(sealed|unknown|plaintext|empty, plaintext count, unclassified count)``.

    The pin is read from the root-owned pin file. sealed.json is not evidence.
    A recorded pin failure is unknown even when the folder has no dump, and a
    newer dump filename does not clear it. A missing or unreadable pin or
    recipient cert, a dump for a different certificate, or a CMS value that
    cannot be parsed is unknown. A folder with no dump and no recorded pin
    failure is empty. A malformed pin-state with no dump is unknown, not empty.
    Plaintext is a dump-candidate judged from the bytes. Any unclassified
    file beside a seal is partial, never yes. Each file has its own node,
    chunk, and read budget. The request deadline is checked before and during
    every file, and the parser is given the time still left.     A directory that
    cannot be listed is unknown. Hardlinks of one inode are parsed once.
    The folder is walked once, iteratively, and any exception is unknown.
    """
    page = PageBudget()
    token = _PAGE.set(page)
    try:
        return _backup_sealing_checked(status_path, page)
    except Exception:
        return "unknown", 0, 0
    finally:
        _PAGE.reset(token)


def _backup_sealing_checked(status_path: str, page: PageBudget) -> tuple[str, int, int]:
    status_file = Path(status_path)
    backup_root = status_file.parent
    if backup_root.is_symlink():
        raise ListingError(str(backup_root))
    if backup_root.is_dir():
        listed, links, folder_fp = _list_backup_files(backup_root, page)
    else:
        listed, links, folder_fp = [], [], ()
    cache_key = (folder_fp, _trust_fingerprint())
    use_cache = _USE_CACHE.get()
    if use_cache:
        cached = _cache_lookup(cache_key)
        if cached is not None:
            return cached

    def finish(result: tuple[str, int, int]) -> tuple[str, int, int]:
        if use_cache:
            _cache_store(cache_key, result)
        return result

    payload: dict[str, Any] = {}
    status_broken = False
    kind, raw = _read_regular(status_file, _BOOKKEEPING_LIMIT, reject_oversize=True)
    if kind == "rejected":
        status_broken = True
    elif kind == "ok":
        try:
            text = raw.decode("utf-8")
            loaded = json.loads(text)
        except (UnicodeError, ValueError, RecursionError, MemoryError):
            status_broken = True
        else:
            if isinstance(loaded, dict):
                payload = loaded
            else:
                status_broken = True
    plaintext, unclassified_files = _classify_listed(backup_root, page, listed, links)
    count = len(plaintext)
    unclassified = len(unclassified_files)
    if status_broken:
        return finish(("unknown", count, unclassified))
    latest = _latest_sealed_dump(backup_root)
    if _pin_failure_blocks(backup_root, payload):
        return finish(("unknown", count, unclassified))
    if latest is None and count == 0:
        if _pin_state_kind(backup_root) == "unparseable":
            return finish(("unknown", 0, unclassified))
        return finish(("empty", 0, unclassified))
    if _pin_state_kind(backup_root) != "ok":
        return finish(("unknown", count, unclassified))
    pin = _trusted_pin_fingerprint()
    if pin is None:
        return finish(("unknown", count, unclassified))
    der, cert_unreadable = _pinned_certificate(pin)
    if cert_unreadable or der is None:
        return finish(("unknown", count, unclassified))
    if latest is None:
        return finish(("plaintext", count, unclassified))
    page.check()
    try:
        matched = file_matches_pinned_cert(latest, der, new_file_budget(page))
    except BudgetExhausted:
        return finish(("unknown", count, unclassified))
    except (CmsVerifyError, OSError, MemoryError, RecursionError, ValueError, OverflowError):
        return finish(("unknown", count, unclassified))
    if matched:
        extra = 0
        kept = 0
        for path in unclassified_files:
            head = _read_prefix(path, _DUMP_PREFIX)
            if head and _is_unclassified_dump_candidate(head):
                extra += 1
            else:
                kept += 1
        return finish(("sealed", count + extra, kept))
    try:
        if file_is_cms_container(latest, new_file_budget(page)):
            return finish(("unknown", count, unclassified))
    except BudgetExhausted:
        return finish(("unknown", count, unclassified))
    except (CmsVerifyError, OSError, MemoryError, RecursionError, ValueError, OverflowError):
        return finish(("unknown", count, unclassified))
    if count:
        return finish(("plaintext", count, unclassified))
    return finish(("unknown", count, unclassified))


def _assemble_status(state: str, legacy: int, unclassified: int) -> dict[str, Any]:
    settings = get_settings()
    provider, note = _embedding_from_env()
    return build_privacy_status(
        PrivacyInputs(
            bind_host=settings.nmr_bind_host,
            public_url=settings.nmr_public_url,
            lan_url=settings.nmr_lan_url,
            public_registration_enabled=settings.public_registration_enabled,
            backup_age_recipient_set=bool((os.environ.get("NMR_BACKUP_AGE_RECIPIENT") or "").strip()),
            backup_local_sealed=state == "sealed",
            backup_unverifiable=state == "unknown",
            backup_no_dumps=state == "empty",
            legacy_plaintext_dumps=legacy,
            backup_unclassified=unclassified,
            rag_generate_off=os.environ.get("NMR_RAG_GENERATE") == "off",
            embedding_provider=provider,
            embedding_note=note,
            ollama_host=_ollama_host(),
        )
    )


def privacy_status_from_settings() -> dict[str, Any]:
    try:
        settings = get_settings()
        state, legacy, unclassified = _backup_sealing(settings.backup_status_path)
    except Exception:
        state, legacy, unclassified = "unknown", 0, 0
    return _assemble_status(state, legacy, unclassified)


_SCAN_EXECUTOR = ThreadPoolExecutor(max_workers=SCAN_CONCURRENCY, thread_name_prefix="nmr-privacy-scan")
_cache_guard = threading.Lock()
_sealing_cache: dict[tuple, tuple[float, tuple[str, int, int]]] = {}
_flights: dict[str, asyncio.Future] = {}
_semaphores: dict[int, asyncio.Semaphore] = {}


def _scan_semaphore(loop: asyncio.AbstractEventLoop) -> asyncio.Semaphore:
    sem = _semaphores.get(id(loop))
    if sem is None:
        sem = asyncio.Semaphore(SCAN_CONCURRENCY)
        _semaphores[id(loop)] = sem
    return sem


def _flight_on_loop(flight: asyncio.Future, loop: asyncio.AbstractEventLoop) -> bool:
    """True when ``flight`` is still running on this loop.

    A future left by a closed loop cannot be awaited here. Following it
    raises and the page becomes unknown even though the folder is readable.
    """
    if flight.done():
        return False
    try:
        bound = flight.get_loop()
    except RuntimeError:
        return False
    return bound is loop and not bound.is_closed()


def _trust_fingerprint() -> tuple:
    """``lstat`` of the pin and the certificate. A missing file is part of the key."""
    rows: list[tuple] = []
    for path in tuple(_PIN_PATHS) + tuple(_CERT_PATHS):
        try:
            info = os.lstat(path)
        except OSError:
            rows.append((str(path), None))
        else:
            rows.append((str(path), info.st_size, info.st_mtime_ns, info.st_ino))
    return tuple(rows)


def _trim_sealing_cache(now: float) -> None:
    stale = [key for key, (stored, _value) in _sealing_cache.items() if now - stored >= SEALING_CACHE_SECONDS]
    for key in stale:
        _sealing_cache.pop(key, None)
    while len(_sealing_cache) > 8:
        oldest = min(_sealing_cache, key=lambda key: _sealing_cache[key][0])
        _sealing_cache.pop(oldest, None)


def _cache_lookup(key: tuple) -> tuple[str, int, int] | None:
    now = time.monotonic()
    with _cache_guard:
        _trim_sealing_cache(now)
        cached = _sealing_cache.get(key)
        if cached is not None and now - cached[0] < SEALING_CACHE_SECONDS:
            return cached[1]
    return None


def _cache_store(key: tuple, value: tuple[str, int, int]) -> None:
    now = time.monotonic()
    with _cache_guard:
        _sealing_cache[key] = (now, value)
        _trim_sealing_cache(now)


def _backup_sealing_for_request(status_path: str) -> tuple[str, int, int]:
    """The HTTP scan. An unchanged folder reuses the verdict for two seconds."""
    token = _USE_CACHE.set(True)
    try:
        return _backup_sealing(status_path)
    finally:
        _USE_CACHE.reset(token)


async def privacy_status_for_request() -> dict[str, Any]:
    """Scan off the event loop. One folder is scanned once; two scans may run at once.

    The verdict is cached inside that scan, keyed on the capped walk (names,
    sizes, mtimes, and inodes). Any exception is ``unknown``, never a 500.
    """
    try:
        status_path = get_settings().backup_status_path
    except Exception:
        return _assemble_status("unknown", 0, 0)
    loop = asyncio.get_running_loop()
    with _cache_guard:
        flight = _flights.get(status_path)
        if flight is None or not _flight_on_loop(flight, loop):
            flight = loop.create_future()
            _flights[status_path] = flight
            leader = True
        else:
            leader = False
    if not leader:
        try:
            sealing = await asyncio.wait_for(asyncio.shield(flight), PAGE_WALL_SECONDS + 1)
        except (asyncio.TimeoutError, Exception):
            return _assemble_status("unknown", 0, 0)
        return _assemble_status(*sealing)
    try:
        async with _scan_semaphore(loop):
            sealing = await loop.run_in_executor(
                _SCAN_EXECUTOR, _backup_sealing_for_request, status_path
            )
        if not flight.done():
            flight.set_result(sealing)
        return _assemble_status(*sealing)
    except Exception:
        sealing = ("unknown", 0, 0)
        if not flight.done():
            flight.set_result(sealing)
        return _assemble_status(*sealing)
    finally:
        with _cache_guard:
            current = _flights.get(status_path)
            if current is flight:
                _flights.pop(status_path, None)
