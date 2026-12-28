"""Root-owned pin for the backup recipient certificate (AD-45).

The certificate in the checkout is writable by the agent user, so it is not a
trust anchor. Before every seal the certificate fingerprint must match a pin
the agent cannot write. A fingerprint change also needs a root-owned ack.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from pathlib import Path

from nmr_backup.seal import SealError, load_recipient, normalize_fingerprint

PIN_MISSING = "pin_missing"
PIN_MISMATCH = "pin_mismatch"
PIN_OWNERSHIP = "pin_ownership"
PIN_SYMLINK = "pin_symlink"
PIN_WRITABLE = "pin_writable"
PIN_ATTESTATION = "pin_attestation"
HOST_PIN_ATTESTATION_ENV = "NMR_BACKUP_HOST_PIN_SHA256"
# Docker Desktop virtiofs (and the older osxfs/grpcfuse shares) do not report
# host uids. fakeowner is the same lie with a different type name: root:wheel
# on the Mac shows up as the container user, and a user-owned file can show up
# as uid 0. st_uid is not evidence on these filesystems.
UNRELIABLE_OWNERSHIP_FS = frozenset(
    {
        "virtiofs",
        "fuse.virtiofs",
        "osxfs",
        "fuse.osxfs",
        "grpcfuse",
        "fuse.grpcfuse",
        "fakeowner",
        "fuse.fakeowner",
    }
)
DEFAULT_PIN_PATH = Path("/Library/Application Support/ParseCI/backup-recipient.sha256")
DEFAULT_ACK_PATH = Path("/Library/Application Support/ParseCI/backup-recipient.ack")
DEFAULT_ACCEPTED_PATH = Path("/Library/Application Support/ParseCI/backup-recipient.accepted")
HOST_PIN_DIR = DEFAULT_PIN_PATH.parent
_WRITABLE = 0o022


class PinError(SealError):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def owner_uid(path: Path) -> int:
    return path.stat().st_uid


def _unescape_mount(value: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(value):
        if value[index] == "\\" and index + 4 <= len(value) and value[index + 1 : index + 4].isdigit():
            out.append(chr(int(value[index + 1 : index + 4], 8)))
            index += 4
            continue
        out.append(value[index])
        index += 1
    return "".join(out)


def _mount_covers(mount_point: str, resolved: Path) -> bool:
    mount = Path(mount_point)
    if mount == resolved:
        return True
    try:
        resolved.relative_to(mount)
    except ValueError:
        return False
    return True


def mount_coverage(path: Path, mounts_text: str | None = None) -> tuple[str, bool] | None:
    """``(fstype, read_only)`` of the longest mount covering ``path``.

    ``None`` when mountinfo cannot be read. Callers then keep the strict
    ownership check.
    """
    if mounts_text is None:
        try:
            mounts_text = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
        except OSError:
            return None
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    best_len = -1
    best: tuple[str, bool] | None = None
    for line in mounts_text.splitlines():
        separator = line.find(" - ")
        if separator < 0:
            continue
        left = line[:separator]
        right = line[separator + 3 :]
        left_fields = left.split()
        if len(left_fields) < 6:
            continue
        mount_point = _unescape_mount(left_fields[4])
        options = left_fields[5].split(",")
        right_fields = right.split()
        if not right_fields or not _mount_covers(mount_point, resolved):
            continue
        score = len(mount_point)
        if score > best_len:
            best_len = score
            best = (right_fields[0], "ro" in options)
    return best


def ownership_required(path: Path, mounts_text: str | None = None) -> bool:
    """Whether ``st_uid == 0`` is meaningful for ``path``.

    A read-only virtiofs mount cannot report the host owner, so the uid check
    is skipped and the host attestation has to match the pin. A writable mount
    of those filesystems is refused: the container user could replace the pin.
    Every other filesystem keeps the uid 0 check. An unknown mount does too.
    """
    coverage = mount_coverage(path, mounts_text)
    if coverage is None:
        return True
    fstype, read_only = coverage
    if fstype not in UNRELIABLE_OWNERSHIP_FS:
        return True
    if not read_only:
        raise PinError(
            PIN_WRITABLE,
            f"backup recipient pin mount is {fstype} and writable; refusing to trust it",
        )
    return False


def describe_pin_trust(path: Path, mounts_text: str | None = None) -> str:
    """One line for the sidecar log: strict linux uid, or attested virtiofs."""
    try:
        required = ownership_required(path, mounts_text)
    except PinError as exc:
        return f"refusing {exc.reason}"
    coverage = mount_coverage(path, mounts_text)
    fstype = "unknown" if coverage is None else coverage[0]
    if required:
        return f"strict {fstype}"
    return f"attested {fstype} read-only"


def _host_attestation(environ: Mapping[str, str]) -> str:
    raw = (environ.get(HOST_PIN_ATTESTATION_ENV) or "").strip()
    if not raw:
        raise PinError(
            PIN_ATTESTATION,
            "host pin attestation is missing; scripts/nmr-up.sh records it after the host ownership check",
        )
    fingerprint = normalize_fingerprint(raw)
    if len(fingerprint) != 64:
        raise PinError(PIN_ATTESTATION, "host pin attestation is not a sha256 fingerprint")
    return fingerprint


def pin_paths_from_env(environ: Mapping[str, str] | None = None) -> tuple[Path, Path, Path]:
    env = os.environ if environ is None else environ
    pin = (env.get("NMR_BACKUP_RECIPIENT_PIN_PATH") or "").strip()
    ack = (env.get("NMR_BACKUP_RECIPIENT_ACK_PATH") or "").strip()
    accepted = (env.get("NMR_BACKUP_RECIPIENT_ACCEPTED_PATH") or "").strip()
    return (
        Path(pin) if pin else DEFAULT_PIN_PATH,
        Path(ack) if ack else DEFAULT_ACK_PATH,
        Path(accepted) if accepted else DEFAULT_ACCEPTED_PATH,
    )


def rotation_baseline(
    backup_root: Path,
    accepted_path: Path,
    *,
    uid_of: Callable[[Path], int] | None = None,
    mounts_text: str | None = None,
) -> str | None:
    """Fingerprint a rotation is judged against.

    A root-owned accepted record is the baseline. Deleting status.json cannot
    drop the ack. A missing accepted file is not a first install: the seal
    still needs an ack. On a read-only virtiofs mount the host attestation
    stands in for uid 0; the file still has to be a single fingerprint.
    """
    lookup = uid_of or owner_uid
    if accepted_path.is_symlink() or accepted_path.exists():
        return read_trusted_fingerprint(
            accepted_path,
            uid_of=lookup,
            what="backup recipient accepted record",
            require_root=ownership_required(accepted_path, mounts_text),
        )
    return "0" * 64


def verify_host_pin(cert: Path, pin_path: Path, *, uid_of: Callable[[Path], int] | None = None) -> str:
    """Compare the cert to the pin using host stat, not a container stat."""
    lookup = uid_of or owner_uid
    recipient = load_recipient(cert)
    pinned = read_trusted_fingerprint(pin_path, uid_of=lookup, what="backup recipient pin")
    if pinned != recipient.sha256:
        raise PinError(
            PIN_MISMATCH,
            "recipient cert does not match the root-owned backup pin; refusing to write a dump",
        )
    return pinned


def verify_host_pin_dir(cert: Path, pin_dir: Path, *, uid_of: Callable[[Path], int] | None = None) -> str:
    """Host stat for the pin, plus the accepted record and ack when they exist.

    The fingerprint is what ``nmr-up.sh`` records for the container. Ownership
    is the Mac's stat. A user-owned accepted record fails here, before compose.
    """
    lookup = uid_of or owner_uid
    fingerprint = verify_host_pin(cert, pin_dir / "backup-recipient.sha256", uid_of=lookup)
    for name, what in (
        ("backup-recipient.accepted", "backup recipient accepted record"),
        ("backup-recipient.ack", "backup recipient ack"),
    ):
        path = pin_dir / name
        if path.is_symlink() or path.exists():
            read_trusted_fingerprint(path, uid_of=lookup, what=what)
    return fingerprint


def host_pin_directory(environ: Mapping[str, str] | None = None) -> Path:
    """Bind-mount source. An env override is not consulted."""
    del environ
    return HOST_PIN_DIR


def previous_recipient_fingerprint(backup_root: Path) -> str | None:
    """Fingerprint of the last sealed run, or a sentinel when that record was stripped.

    A missing status file is a first install. A sealed success whose fingerprint
    was removed is not: the next seal has to be acked.
    """
    path = backup_root / "status.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "0" * 64
    if not isinstance(payload, dict):
        return "0" * 64
    raw = payload.get("recipient_sha256")
    if isinstance(raw, str):
        fingerprint = normalize_fingerprint(raw)
        if len(fingerprint) == 64:
            return fingerprint
    sealed = str(payload.get("local_encryption") or "").startswith("cms-")
    if payload.get("last_success_id") and sealed:
        return "0" * 64
    return None


def _one_fingerprint(text: str, what: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    if len(lines) != 1:
        raise PinError(PIN_MISSING, f"{what} must contain one sha256 fingerprint")
    fingerprint = normalize_fingerprint(lines[0])
    if len(fingerprint) != 64:
        raise PinError(PIN_MISSING, f"{what} is not a sha256 fingerprint")
    return fingerprint


def _require_trusted(
    path: Path,
    uid_of: Callable[[Path], int],
    what: str,
    *,
    require_root: bool = True,
) -> None:
    try:
        uid = uid_of(path)
        mode = path.stat().st_mode
    except OSError as exc:
        raise PinError(PIN_MISSING, f"{what} is unreadable: {path}") from exc
    if require_root and uid != 0:
        raise PinError(PIN_OWNERSHIP, f"{what} is not root-owned: {path}")
    if mode & _WRITABLE:
        raise PinError(PIN_WRITABLE, f"{what} is group- or world-writable: {path}")


def read_trusted_fingerprint(
    path: Path,
    *,
    uid_of: Callable[[Path], int],
    what: str,
    require_root: bool = True,
) -> str:
    """Read one fingerprint.

    Fail closed unless the path and its directory are not group- or
    world-writable. Root ownership is required when the mount reports real
    uids. On read-only virtiofs, ``require_root`` is false and the caller
    checks the host attestation instead.
    """
    if path.is_symlink():
        raise PinError(PIN_SYMLINK, f"{what} is a symlink: {path}")
    if not path.is_file():
        raise PinError(PIN_MISSING, f"{what} is missing: {path}")
    _require_trusted(path, uid_of, what, require_root=require_root)
    parent = path.parent
    if parent.is_symlink():
        raise PinError(PIN_SYMLINK, f"{what} directory is a symlink: {parent}")
    _require_trusted(parent, uid_of, f"{what} directory", require_root=require_root)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PinError(PIN_MISSING, f"{what} is unreadable: {path}") from exc
    return _one_fingerprint(text, what)


def authorize_recipient(
    cert_fingerprint: str,
    *,
    pin_path: Path,
    ack_path: Path,
    previous_fingerprint: str | None = None,
    uid_of: Callable[[Path], int] | None = None,
    mounts_text: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Raise PinError before a seal when the cert is not pinned, or a rotation is not acked.

    On a read-only virtiofs mount, uid 0 is not evidence. The certificate, the
    pin file, and the host attestation recorded by ``nmr-up.sh`` must all be
    the same SHA-256. A host attestation does not skip the uid check on a
    Linux bind mount.
    """
    lookup = uid_of or owner_uid
    env = os.environ if environ is None else environ
    cert_fp = normalize_fingerprint(cert_fingerprint)
    if len(cert_fp) != 64:
        raise PinError(PIN_MISMATCH, "recipient certificate has no sha256 fingerprint")
    require_root = ownership_required(pin_path, mounts_text)
    pinned = read_trusted_fingerprint(
        pin_path,
        uid_of=lookup,
        what="backup recipient pin",
        require_root=require_root,
    )
    if pinned != cert_fp:
        raise PinError(
            PIN_MISMATCH,
            "recipient cert does not match the root-owned backup pin; refusing to write a dump",
        )
    if not require_root:
        attested = _host_attestation(env)
        if attested != pinned:
            raise PinError(
                PIN_ATTESTATION,
                "host pin attestation does not match the mounted backup pin; refusing to write a dump",
            )
    previous = normalize_fingerprint(previous_fingerprint or "")
    rotating = len(previous) == 64 and previous != cert_fp
    ack_present = ack_path.is_symlink() or ack_path.exists()
    if not rotating and not ack_present:
        return
    try:
        acked = read_trusted_fingerprint(
            ack_path,
            uid_of=lookup,
            what="backup recipient ack",
            require_root=ownership_required(ack_path, mounts_text),
        )
    except PinError as exc:
        if rotating and not ack_path.exists() and not ack_path.is_symlink():
            raise PinError(
                PIN_MISMATCH,
                "recipient rotation requires a root-owned ack pinning the new certificate fingerprint",
            ) from exc
        raise
    if acked != cert_fp:
        raise PinError(
            PIN_MISMATCH,
            "recipient rotation ack does not pin the new certificate fingerprint",
        )
