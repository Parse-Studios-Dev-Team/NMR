"""Stateless AES-GCM handles and caller-bound payee tokens.

The seal is the handle. Real ids are not stored beside it and are not written
into logs here. Key bytes are read from the environment or a mode-600 file.
A missing or short key is an error. They are never logged.

The public handle is a fixed-length URL-safe base64 string of about 100
characters. The masked row is not stored in the seal; a later read re-fetches it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import stat
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENV_KEYS = "NMR_HANDLE_KEYS"
ENV_ACTIVE = "NMR_HANDLE_ACTIVE_KEY_ID"
ENV_PREVIOUS = "NMR_HANDLE_PREVIOUS_KEY_ID"
ENV_ROTATED = "NMR_HANDLE_ROTATED_AT"
ENV_REVOKED = "NMR_HANDLE_REVOKED_KEY_IDS"
ENV_TTL = "NMR_HANDLE_TTL_SECONDS"
ENV_KEY_FILE = "NMR_HANDLE_KEY_FILE"

DEFAULT_TTL = 300
MAX_TTL = 600
# Verifier and issuer clocks may disagree by this many seconds, and no more.
MAX_CLOCK_SKEW = 30
KEY_LEN = 32
KEY_ID_LEN = 8
NONCE_LEN = 12
CALLER_MAC = 10
CRED_MAC = 11
# issued_at u32, expires_at u32, real_id u64, kind u8, caller mac, credential mac.
PLAIN_LEN = 4 + 4 + 8 + 1 + CALLER_MAC + CRED_MAC
# version + key id + nonce + ciphertext and tag. 75 bytes is 100 base64url chars.
BLOB_LEN = 1 + KEY_ID_LEN + NONCE_LEN + PLAIN_LEN + 16
PUBLIC_LEN = 100
VERSION = b"\x01"
_B64_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_KIND_CODES = {
    "ledger": 1,
    "scheduled": 2,
    "proposal": 3,
    "category": 4,
    "debt": 5,
    "account": 6,
    # A statement line has no ledger id. It must not open as a ledger row.
    "line": 7,
}
_KIND_NAMES = {code: name for name, code in _KIND_CODES.items()}

_DUMMY_KEY = b"\x00" * KEY_LEN
_BURN_NONCE = b"\x11" * NONCE_LEN
_BURN_AAD = VERSION + (b"\x00" * KEY_ID_LEN)
_BURN_CT = bytearray(
    AESGCM(b"\x22" * KEY_LEN).encrypt(_BURN_NONCE, b"\x00" * PLAIN_LEN, _BURN_AAD)
)
_BURN_CT[-1] ^= 0x01
_BURN_CT = bytes(_BURN_CT)

class HandleConfigError(Exception):
    """Key or TTL configuration cannot be used. The message names no key bytes."""


@dataclass(frozen=True)
class HandleConfig:
    keys: dict[str, bytes]
    active: str
    previous: str | None
    rotated_at: int | None
    revoked: frozenset[str]
    ttl: int

    @property
    def active_key(self) -> bytes:
        return self.keys[self.active]


def now() -> int:
    """Unix seconds. Tests replace this. A handle's expiry does not move."""
    return int(time.time())


def looks_like_sealed_handle(value: object) -> bool:
    """True for the fixed-length token. This does not verify the AEAD."""
    if not isinstance(value, str) or len(value) != PUBLIC_LEN:
        return False
    return all(char in _B64_ALPHABET for char in value)


def configured_ttl() -> int:
    raw = os.environ.get(ENV_TTL)
    if raw is None or not raw.strip():
        return DEFAULT_TTL
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise HandleConfigError("handle ttl must be from 1 to 600 seconds") from exc
    if value < 1 or value > MAX_TTL:
        raise HandleConfigError("handle ttl must be from 1 to 600 seconds")
    return value


def normalize_payee(value: str) -> str:
    """NFKC then casefold. Spaces and punctuation stay."""
    return unicodedata.normalize("NFKC", value).casefold()


def payee_token(key: bytes, caller: str, payee: str, credential: str = "") -> str:
    """HMAC(server key, caller, credential, normalized payee)."""
    material = b"\x00".join(
        (
            b"payee",
            caller.encode("utf-8"),
            credential.encode("utf-8"),
            normalize_payee(payee).encode("utf-8"),
        )
    )
    digest = hmac.new(key, material, hashlib.sha256).hexdigest()
    return "Vendor-" + digest[:32]


def _revoked_list(parsed: object) -> list[object]:
    """Revoked ids from a key file. A present non-list refuses startup."""
    if not isinstance(parsed, dict):
        raise HandleConfigError("handle key rejected")
    if "revoked" not in parsed:
        return []
    raw = parsed.get("revoked")
    if not isinstance(raw, list):
        raise HandleConfigError("handle key rejected")
    return raw


def _file_revoked_ids(root: Path | None) -> frozenset[str]:
    """Revoked ids stored in a key file. A missing file contributes nothing.

    A file that exists but cannot be read, or is not JSON, refuses startup.
    Dropping its revoked list would keep a retired key alive.
    """
    paths: list[Path] = []
    env_path = os.environ.get(ENV_KEY_FILE)
    if env_path:
        paths.append(Path(env_path).expanduser())
    if root is not None:
        paths.append(root / "handle-keys.json")
    found: set[str] = set()
    for path in paths:
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise HandleConfigError("handle key not readable") from exc
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise HandleConfigError("handle key not readable") from exc
        for item in _revoked_list(parsed):
            label = str(item).strip()
            if label:
                found.add(label)
    return frozenset(found)


def load_config(root: Path | None) -> HandleConfig:
    """Env or an existing key file. A missing key is an error, not a default.

    Env revoked ids are added to the file's revoked list. They never replace it.
    """
    ttl = configured_ttl()
    file_revoked = _file_revoked_ids(root)
    from_env = _config_from_env(ttl)
    if from_env is not None:
        return HandleConfig(
            keys=from_env.keys,
            active=from_env.active,
            previous=from_env.previous,
            rotated_at=from_env.rotated_at,
            revoked=from_env.revoked | file_revoked,
            ttl=from_env.ttl,
        )
    if root is not None:
        path = root / "handle-keys.json"
        if path.is_file():
            return _read_key_file(path, ttl)
    raise HandleConfigError("handle key unavailable")


def seal(
    config: HandleConfig,
    *,
    caller: str,
    credential: str,
    kind: str,
    real_id: int | None,
    shape: dict[str, Any],
    issued_at: int | None = None,
    expires_at: int | None = None,
) -> str:
    """Seal one handle under the active key. A new 96-bit nonce every time."""
    if not caller or not credential:
        raise HandleConfigError("handle identity rejected")
    if config.active in config.revoked or config.active not in config.keys:
        raise HandleConfigError("handle key unavailable")
    nonce = secrets.token_bytes(NONCE_LEN)
    if len(nonce) != NONCE_LEN:
        raise HandleConfigError("handle nonce unavailable")
    issued = now() if issued_at is None else issued_at
    expires = issued + config.ttl if expires_at is None else expires_at
    sealing_key = config.keys[config.active]
    plaintext = _pack_fields(
        key=sealing_key,
        caller=caller,
        credential=credential,
        kind=kind,
        real_id=real_id,
        issued_at=issued,
        expires_at=expires,
        shape=shape,
    )
    key_id = _key_id_bytes(config.active)
    ciphertext = AESGCM(sealing_key).encrypt(nonce, plaintext, _aad(key_id))
    return pack_token(key_id, nonce, ciphertext)


def open_token(
    token: object,
    config: HandleConfig,
    *,
    caller: str,
    credential: str,
    kind: str | None,
) -> dict[str, Any] | None:
    """Verify one handle. Every failure is None. Comparisons are constant-time."""
    try:
        parsed = _parse_token(token)
    except (ValueError, OverflowError, TypeError):
        parsed = None
    well_formed = parsed is not None
    if parsed is None:
        key_id = b"\x00" * KEY_ID_LEN
        nonce = _BURN_NONCE
        ciphertext = _BURN_CT
        key = _DUMMY_KEY
        status = "missing"
    else:
        key_id, nonce, ciphertext = parsed
        key, status = _select_key(key_id, config)
    aad = _aad(key_id)
    tag_ok = False
    plaintext: bytes | None = None
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
        tag_ok = len(plaintext) == PLAIN_LEN
    except Exception:
        tag_ok = False
        plaintext = None
    if tag_ok and plaintext is not None:
        fields = _unpack_fields(plaintext)
    else:
        fields = _zero_fields()
    expected_caller = _mac(key, b"caller", caller, CALLER_MAC)
    expected_cred = _mac(key, b"credential", credential, CRED_MAC)
    if kind is None:
        expected_kind = fields["kind_bytes"]
    else:
        expected_kind = bytes([_KIND_CODES.get(kind, 0)])
    caller_ok = hmac.compare_digest(fields["caller_bytes"], expected_caller)
    cred_ok = hmac.compare_digest(fields["credential_bytes"], expected_cred)
    kind_ok = hmac.compare_digest(fields["kind_bytes"], expected_kind)
    current = now()
    expired = current >= fields["expires_at"]
    # A far-future expiry, or an issue time past the skew bound, is rejected.
    # Skew does not stretch a handle past the expiry sealed into it.
    future_issue = fields["issued_at"] > current + MAX_CLOCK_SKEW
    lifetime = fields["expires_at"] > fields["issued_at"] + MAX_TTL
    beyond = fields["expires_at"] > current + MAX_TTL + MAX_CLOCK_SKEW
    key_ok = status in {"active", "grace"}
    ok = (
        (1 if well_formed else 0)
        & (1 if tag_ok else 0)
        & (1 if caller_ok else 0)
        & (1 if cred_ok else 0)
        & (1 if kind_ok else 0)
        & (0 if expired else 1)
        & (0 if future_issue else 1)
        & (0 if lifetime else 1)
        & (0 if beyond else 1)
        & (1 if key_ok else 0)
    )
    if ok != 1:
        return None
    return {
        "kind": fields["kind"],
        "real_id": fields["real_id"],
        "shape": fields["shape"],
        "expires_at": fields["expires_at"],
    }


def _parse_token(token: object) -> tuple[bytes, bytes, bytes] | None:
    """Integer seals, or a base64 blob of the same fixed length. Bad input is None."""
    if type(token) is int:
        return split_token(token)
    if isinstance(token, str):
        return _split_base64(token)
    return None


def _split_base64(token: str) -> tuple[bytes, bytes, bytes] | None:
    if not token or len(token) > 8192:
        return None
    padded = token + ("=" * (-len(token) % 4))
    try:
        blob = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
    except Exception:
        return None
    return _parts_from_blob(blob)


def split_token(token: object) -> tuple[bytes, bytes, bytes] | None:
    """Key id, nonce, and ciphertext. None when the public integer is not a seal."""
    return _parts_from_blob(_decode(token))


def _parts_from_blob(blob: bytes | None) -> tuple[bytes, bytes, bytes] | None:
    if blob is None or len(blob) != BLOB_LEN or blob[:1] != VERSION:
        return None
    key_id = blob[1:1 + KEY_ID_LEN]
    nonce = blob[1 + KEY_ID_LEN:1 + KEY_ID_LEN + NONCE_LEN]
    ciphertext = blob[1 + KEY_ID_LEN + NONCE_LEN:]
    if len(nonce) != NONCE_LEN or len(ciphertext) != PLAIN_LEN + 16:
        return None
    return key_id, nonce, ciphertext


def pack_token(key_id: bytes, nonce: bytes, ciphertext: bytes) -> str:
    """Rebuild a public integer. This does not re-encrypt."""
    if len(key_id) != KEY_ID_LEN or len(nonce) != NONCE_LEN:
        raise HandleConfigError("handle parts are the wrong length")
    blob = VERSION + key_id + nonce + ciphertext
    if len(blob) != BLOB_LEN:
        raise HandleConfigError("handle parts are the wrong length")
    return _encode(blob)


def _config_from_env(ttl: int) -> HandleConfig | None:
    raw = os.environ.get(ENV_KEYS)
    if raw is None or not raw.strip():
        path = os.environ.get(ENV_KEY_FILE)
        if not path:
            return None
        return _read_key_file(Path(path).expanduser(), ttl)
    keys: dict[str, bytes] = {}
    for part in raw.split(","):
        piece = part.strip()
        if not piece:
            continue
        if ":" not in piece:
            raise HandleConfigError("handle key rejected")
        name, encoded = piece.split(":", 1)
        name = name.strip()
        if not _key_id_text(name):
            raise HandleConfigError("handle key rejected")
        try:
            material = base64.b64decode(encoded.strip(), validate=True)
        except Exception as exc:
            raise HandleConfigError("handle key rejected") from exc
        if len(material) != KEY_LEN:
            raise HandleConfigError("handle key rejected")
        keys[name] = material
    if not keys:
        raise HandleConfigError("handle key rejected")
    active = (os.environ.get(ENV_ACTIVE) or "").strip()
    if not active:
        if len(keys) != 1:
            raise HandleConfigError("handle key rejected")
        active = next(iter(keys))
    if active not in keys:
        raise HandleConfigError("handle key rejected")
    previous = (os.environ.get(ENV_PREVIOUS) or "").strip() or None
    if previous is not None and previous not in keys:
        raise HandleConfigError("handle key rejected")
    rotated = _optional_unix(os.environ.get(ENV_ROTATED))
    revoked = _revoked_from_env()
    return HandleConfig(
        keys=keys,
        active=active,
        previous=previous,
        rotated_at=rotated,
        revoked=revoked,
        ttl=ttl,
    )


def _read_key_file(path: Path, ttl: int) -> HandleConfig:
    try:
        mode = path.stat().st_mode
    except OSError as exc:
        raise HandleConfigError("handle key not readable") from exc
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise HandleConfigError("handle key file must be mode 600")
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HandleConfigError("handle key not readable") from exc
    if not isinstance(parsed, dict):
        raise HandleConfigError("handle key rejected")
    raw_keys = parsed.get("keys")
    if not isinstance(raw_keys, dict) or not raw_keys:
        raise HandleConfigError("handle key rejected")
    keys: dict[str, bytes] = {}
    for name, encoded in raw_keys.items():
        if not isinstance(name, str) or not isinstance(encoded, str) or not _key_id_text(name):
            raise HandleConfigError("handle key rejected")
        try:
            material = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise HandleConfigError("handle key rejected") from exc
        if len(material) != KEY_LEN:
            raise HandleConfigError("handle key rejected")
        keys[name] = material
    active = parsed.get("active")
    if not isinstance(active, str) or active not in keys:
        raise HandleConfigError("handle key rejected")
    previous = parsed.get("previous")
    if previous is not None and (not isinstance(previous, str) or previous not in keys):
        raise HandleConfigError("handle key rejected")
    rotated = parsed.get("rotated_at")
    rotated_at = rotated if type(rotated) is int and rotated >= 0 else None
    revoked = frozenset(str(item).strip() for item in _revoked_list(parsed) if str(item).strip())
    env_previous = (os.environ.get(ENV_PREVIOUS) or "").strip()
    env_rotated = _optional_unix(os.environ.get(ENV_ROTATED))
    env_revoked = _revoked_from_env()
    if env_previous:
        if env_previous not in keys:
            raise HandleConfigError("handle key rejected")
        previous = env_previous
    if env_rotated is not None:
        rotated_at = env_rotated
    revoked = revoked | env_revoked
    active_env = (os.environ.get(ENV_ACTIVE) or "").strip()
    if active_env:
        if active_env not in keys:
            raise HandleConfigError("handle key rejected")
        active = active_env
    return HandleConfig(
        keys=keys,
        active=active,
        previous=previous if isinstance(previous, str) else None,
        rotated_at=rotated_at,
        revoked=revoked,
        ttl=ttl,
    )


def _revoked_from_env() -> frozenset[str]:
    raw = (os.environ.get(ENV_REVOKED) or "").strip()
    if not raw:
        return frozenset()
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def _optional_unix(raw: str | None) -> int | None:
    if raw is None or not raw.strip():
        return None
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise HandleConfigError("handle key rejected") from exc
    if value < 0:
        raise HandleConfigError("handle key rejected")
    return value


def _key_id_text(name: str) -> bool:
    if not name or len(name) > KEY_ID_LEN:
        return False
    return name.isascii() and name.isprintable() and ":" not in name and "," not in name


def _key_id_bytes(name: str) -> bytes:
    return name.encode("ascii").ljust(KEY_ID_LEN, b"\x00")


def _aad(key_id: bytes) -> bytes:
    return VERSION + key_id


def _select_key(key_id: bytes, config: HandleConfig) -> tuple[bytes, str]:
    name = key_id.split(b"\x00", 1)[0].decode("ascii", errors="ignore")
    material = config.keys.get(name, _DUMMY_KEY)
    if name in config.revoked:
        return material, "revoked"
    if name == config.active and name in config.keys:
        return material, "active"
    if name == config.previous and name in config.keys:
        # A future rotation stamp must not stretch the grace past one TTL.
        if config.rotated_at is None or config.rotated_at > now():
            return material, "retired"
        if now() >= config.rotated_at + config.ttl:
            return material, "retired"
        return material, "grace"
    return _DUMMY_KEY, "missing"


def _pad(value: str, length: int) -> bytes | None:
    try:
        raw = value.encode("utf-8")
    except Exception:
        return None
    if len(raw) > length or b"\x00" in raw:
        return None
    return raw.ljust(length, b"\x00")


def _mac(key: bytes, label: bytes, value: str, size: int) -> bytes:
    return hmac.new(key, label + b"\x00" + value.encode("utf-8"), hashlib.sha256).digest()[:size]


def _pack_fields(
    *,
    key: bytes,
    caller: str,
    credential: str,
    kind: str,
    real_id: int | None,
    issued_at: int,
    expires_at: int,
    shape: dict[str, Any],
) -> bytes:
    del shape
    code = _KIND_CODES.get(kind)
    if code is None:
        raise HandleConfigError("handle identity rejected")
    if real_id is None:
        stored_id = 0
    elif type(real_id) is int and 0 < real_id < 2**64:
        stored_id = real_id
    else:
        raise HandleConfigError("handle identity rejected")
    if issued_at < 0 or issued_at >= 2**32 or expires_at < 0 or expires_at >= 2**32:
        raise HandleConfigError("handle identity rejected")
    return (
        issued_at.to_bytes(4, "big")
        + expires_at.to_bytes(4, "big")
        + stored_id.to_bytes(8, "big")
        + bytes([code])
        + _mac(key, b"caller", caller, CALLER_MAC)
        + _mac(key, b"credential", credential, CRED_MAC)
    )


def _zero_fields() -> dict[str, Any]:
    return {
        "kind_bytes": b"\x00",
        "caller_bytes": b"\x00" * CALLER_MAC,
        "credential_bytes": b"\x00" * CRED_MAC,
        "kind": "",
        "real_id": None,
        "shape": {},
        "issued_at": 0,
        "expires_at": 0,
    }


def _unpack_fields(plaintext: bytes) -> dict[str, Any]:
    if len(plaintext) != PLAIN_LEN:
        return _zero_fields()
    issued_at = int.from_bytes(plaintext[:4], "big")
    expires_at = int.from_bytes(plaintext[4:8], "big")
    stored_id = int.from_bytes(plaintext[8:16], "big")
    code = plaintext[16]
    caller_b = plaintext[17:17 + CALLER_MAC]
    cred_b = plaintext[17 + CALLER_MAC:17 + CALLER_MAC + CRED_MAC]
    return {
        "kind_bytes": bytes([code]),
        "caller_bytes": caller_b,
        "credential_bytes": cred_b,
        "kind": _KIND_NAMES.get(code, ""),
        "real_id": stored_id if stored_id > 0 else None,
        "shape": {},
        "issued_at": issued_at,
        "expires_at": expires_at,
    }


def _encode(blob: bytes) -> str:
    if len(blob) != BLOB_LEN:
        raise HandleConfigError("handle identity rejected")
    text = base64.urlsafe_b64encode(blob).decode("ascii").rstrip("=")
    if len(text) != PUBLIC_LEN:
        raise HandleConfigError("handle identity rejected")
    return text


def _decode(token: object) -> bytes | None:
    if not isinstance(token, str) or len(token) != PUBLIC_LEN:
        return None
    if any(char not in _B64_ALPHABET for char in token):
        return None
    try:
        blob = base64.urlsafe_b64decode(token + "==")
    except Exception:
        return None
    if len(blob) != BLOB_LEN:
        return None
    return blob
