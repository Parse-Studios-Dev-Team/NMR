"""Seal dumps to an offline public key so no plaintext dump is written to disk.

pg_dump -Fc streams through this process into two consumers at once:

* ``openssl cms -encrypt -aes-256-gcm`` (RSA-OAEP-SHA256 key transport, AES-256-GCM
  AuthEnvelopedData) writing ``<id>.dump.cms``, and
* ``pg_restore`` into the verify database, so ``restored_ok`` still means a
  full restore matched table counts.

The recipient is an X.509 certificate holding only a public key. The private
key is kept off this Mac; decrypting needs it (see docs/ops/database-and-backups.md).
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from nmr_backup.atomic import promote_partial
from nmr_backup.checksum import sha256_file
from nmr_backup.runtime_env import ensure_private_tmp, subprocess_env, trusted_executable

SEALED_SUFFIX = ".dump.cms"
SCHEME = "cms-authenveloped/rsaes-oaep-sha256/aes-256-gcm+mlkem1024"
MIN_KEY_BITS = 3072
MIN_VALID_DAYS = 30
CHUNK = 1 << 20
HEADER_BYTES = 4096

# DER-encoded OIDs that must appear in a sealed file's header.
OID_AUTH_ENVELOPED = bytes.fromhex("060b2a864886f70d0109100117")  # 1.2.840.113549.1.9.16.1.23
OID_RSAES_OAEP = bytes.fromhex("06092a864886f70d010107")  # 1.2.840.113549.1.1.7
OID_SHA256 = bytes.fromhex("0609608648016503040201")  # 2.16.840.1.101.3.4.2.1
OID_AES_256_GCM = bytes.fromhex("060960864801650304012e")  # 2.16.840.1.101.3.4.1.46
OID_SHA256_VALUE = bytes.fromhex("608648016503040201")
OID_MGF1_VALUE = bytes.fromhex("2a864886f70d010108")
OID_OAEP_VALUE = bytes.fromhex("2a864886f70d010107")
OID_GCM_VALUE = bytes.fromhex("60864801650304012e")
# Not a size ceiling. check_sealed walks chunk lengths, not a 64MB buffer cap.
CMS_PARSE_LIMIT = 64 * 1024 * 1024
CMS_NODE_LIMIT = 4096
CMS_CHUNK_LIMIT = 500_000
CMS_TIME_BUDGET_SECONDS = 1.0


class SealError(RuntimeError):
    pass


@dataclass(frozen=True)
class Recipient:
    path: Path
    sha256: str  # SHA-256 of the certificate DER, lowercase hex
    serial: str  # uppercase hex, no separators
    pem: bytes  # exact bytes read once; openssl never re-reads path
    der: bytes
    issuer_der: bytes
    spki: bytes

    @property
    def fp12(self) -> str:
        return self.sha256[:12]


@dataclass(frozen=True)
class SealedDump:
    path: Path
    sha256: str
    bytes: int
    plaintext_sha256: str
    plaintext_bytes: int
    restore_rc: int | None
    plaintext_was_pgdmp: bool = False


def openssl_path() -> str:
    try:
        return trusted_executable("openssl")
    except RuntimeError as exc:
        raise SealError("openssl is not on the fixed binary path") from exc


def _x509_bytes(pem: bytes, *args: str) -> str:
    """Run openssl x509 on ``pem`` via stdin. The certificate path is not opened."""
    done = subprocess.run(
        [openssl_path(), "x509", "-in", "/dev/stdin", "-noout", *args],
        input=pem,
        check=False,
        capture_output=True,
        env=subprocess_env(),
    )
    if done.returncode != 0:
        raise SealError(f"recipient cert check failed: x509 {' '.join(args)}")
    return done.stdout.decode()


def normalize_fingerprint(value: str) -> str:
    return re.sub(r"[^0-9a-f]", "", value.lower())


def _read_tlv(buf: bytes, offset: int) -> tuple[int, int, int]:
    """Return (tag, value_start, value_end) for one definite-length DER element."""
    if offset + 2 > len(buf):
        raise SealError("could not read recipient certificate")
    tag = buf[offset]
    length_byte = buf[offset + 1]
    if length_byte < 0x80:
        start = offset + 2
        length = length_byte
    else:
        count = length_byte & 0x7F
        if count == 0 or offset + 2 + count > len(buf):
            raise SealError("could not read recipient certificate")
        start = offset + 2 + count
        length = int.from_bytes(buf[offset + 2:start], "big")
    end = start + length
    if end > len(buf):
        raise SealError("could not read recipient certificate")
    return tag, start, end


def _issuer_and_spki(der: bytes) -> tuple[bytes, bytes]:
    """Issuer Name and SubjectPublicKeyInfo TLVs from one certificate."""
    tag, cert_start, _cert_end = _read_tlv(der, 0)
    if tag != 0x30:
        raise SealError("could not read recipient certificate")
    tag, tbs_start, _tbs_end = _read_tlv(der, cert_start)
    if tag != 0x30:
        raise SealError("could not read recipient certificate")
    pos = tbs_start
    tag, _start, end = _read_tlv(der, pos)
    if tag == 0xA0:
        pos = end
    tag, _start, end = _read_tlv(der, pos)
    if tag != 0x02:
        raise SealError("could not read recipient serial")
    pos = end
    for _field in range(2):
        tag, _start, end = _read_tlv(der, pos)
        if tag != 0x30:
            raise SealError("could not read recipient issuer")
        if _field == 1:
            issuer = der[pos:end]
        pos = end
    tag, _start, end = _read_tlv(der, pos)
    if tag != 0x30:
        raise SealError("could not read recipient validity")
    pos = end
    tag, _start, end = _read_tlv(der, pos)
    if tag != 0x30:
        raise SealError("could not read recipient subject")
    pos = end
    tag, _start, end = _read_tlv(der, pos)
    if tag != 0x30:
        raise SealError("could not read recipient key")
    return issuer, der[pos:end]


@contextmanager
def _sealed_cert_fd(pem: bytes) -> Iterator[int]:
    """A write-sealed memfd holding exactly ``pem``. There is no path to swap."""
    fd = os.memfd_create("nmr-recipient", os.MFD_ALLOW_SEALING)
    try:
        written = os.write(fd, pem)
        if written != len(pem):
            raise SealError("could not hold the recipient certificate")
        os.lseek(fd, 0, os.SEEK_SET)
        # CPython 3.12 does not define these. The Linux values are stable.
        add_seals = int(getattr(fcntl, "F_ADD_SEALS", 1033))
        seals = (
            int(getattr(fcntl, "F_SEAL_WRITE", 8))
            | int(getattr(fcntl, "F_SEAL_GROW", 4))
            | int(getattr(fcntl, "F_SEAL_SHRINK", 2))
            | int(getattr(fcntl, "F_SEAL_SEAL", 1))
        )
        try:
            fcntl.fcntl(fd, add_seals, seals)
        except (AttributeError, OSError) as exc:
            raise SealError("could not seal the recipient certificate bytes") from exc
        os.lseek(fd, 0, os.SEEK_SET)
        got = os.read(fd, len(pem) + 1)
        if got != pem:
            raise SealError("recipient certificate bytes changed before seal")
        os.lseek(fd, 0, os.SEEK_SET)
        yield fd
    finally:
        os.close(fd)


class _CmsNode:
    __slots__ = ("tag", "children")

    def __init__(self, tag: int, children: list[_CmsNode]) -> None:
        self.tag = tag
        self.children = children


_DATA_OID_TLV = bytes.fromhex("06092a864886f70d010701")
_GCM_OID_TLV = OID_AES_256_GCM
_CONTENT_TAGS = {0x04, 0x24, 0x80, 0xA0}


def _note_chunk(budget: list[int]) -> None:
    if len(budget) < 3:
        budget.append(0)
        budget.append(int(time.monotonic() * 1000))
    budget[1] += 1
    if budget[1] > CMS_CHUNK_LIMIT:
        raise SealError("sealed dump is too large to verify")
    if budget[1] % 4096 == 0 and time.monotonic() * 1000 - budget[2] > CMS_TIME_BUDGET_SECONDS * 1000:
        raise SealError("sealed dump is too large to verify")


def _ber_header(buf: bytes, offset: int) -> tuple[int, int, int, bool]:
    if offset + 2 > len(buf):
        raise SealError("sealed dump is truncated")
    tag = buf[offset]
    length_byte = buf[offset + 1]
    if length_byte == 0x80:
        return tag, offset + 2, offset + 2, True
    if length_byte < 0x80:
        start = offset + 2
        end = start + length_byte
    else:
        count = length_byte & 0x7F
        if count == 0 or offset + 2 + count > len(buf):
            raise SealError("sealed dump is truncated")
        start = offset + 2 + count
        end = start + int.from_bytes(buf[offset + 2:start], "big")
    if end > len(buf) or end < start:
        raise SealError("sealed dump is truncated")
    return tag, start, end, False


def _ciphertext_end(buf: bytes, offset: int, depth: int, budget: list[int]) -> int:
    """End of encrypted content: a definite primitive or constructed 04 chunks.

    Matches what ``openssl cms -encrypt -stream`` writes. This is the write
    path: it just encrypted the bytes, so it checks the shape and not whether
    the first chunk looks like plaintext.
    """
    if depth > 32:
        raise SealError("sealed dump is too large to verify")
    tag, start, end, indefinite = _ber_header(buf, offset)
    if tag not in _CONTENT_TAGS:
        raise SealError("sealed dump ciphertext is not an octet string")
    if tag in {0x04, 0x80}:
        if indefinite or start == end:
            raise SealError("sealed dump ciphertext is empty")
        _note_chunk(budget)
        return end
    pos = start
    limit = None if indefinite else end
    saw = False
    while True:
        if limit is None:
            if pos + 2 > len(buf):
                raise SealError("sealed dump is truncated")
            if buf[pos] == 0 and buf[pos + 1] == 0:
                if not saw:
                    raise SealError("sealed dump ciphertext is empty")
                return pos + 2
        elif pos == limit:
            if not saw:
                raise SealError("sealed dump ciphertext is empty")
            return pos
        elif pos > limit:
            raise SealError("sealed dump is truncated")
        child_tag, child_start, child_end, child_indefinite = _ber_header(buf, pos)
        if child_tag != 0x04 or child_indefinite:
            raise SealError("sealed dump ciphertext is not an octet string")
        if child_start != child_end:
            saw = True
        _note_chunk(budget)
        pos = child_end


def _parse_cms(buf: bytes, offset: int, depth: int = 0, budget: list[int] | None = None) -> tuple[_CmsNode, int]:
    """One BER element, including the indefinite lengths openssl -stream writes."""
    if budget is None:
        budget = [0]
    budget[0] += 1
    if depth > 32 or budget[0] > CMS_NODE_LIMIT or offset + 2 > len(buf):
        raise SealError("could not read the sealed dump")
    tag = buf[offset]
    length_byte = buf[offset + 1]
    if length_byte == 0x80:
        if tag & 0x20 == 0:
            raise SealError("could not read the sealed dump")
        children, cursor = _cms_nodes(buf, offset + 2, None, depth, budget)
        return _CmsNode(tag, children), cursor
    if length_byte < 0x80:
        start = offset + 2
        length = length_byte
    else:
        count = length_byte & 0x7F
        if count == 0 or offset + 2 + count > len(buf):
            raise SealError("could not read the sealed dump")
        start = offset + 2 + count
        length = int.from_bytes(buf[offset + 2 : start], "big")
    end = start + length
    if end > len(buf):
        raise SealError("could not read the sealed dump")
    children: list[_CmsNode] = []
    if tag & 0x20:
        children, cursor = _cms_nodes(buf, start, end, depth, budget)
        if cursor != end:
            raise SealError("could not read the sealed dump")
    return _CmsNode(tag, children), end


def _cms_nodes(
    buf: bytes,
    pos: int,
    limit: int | None,
    depth: int,
    budget: list[int],
) -> tuple[list[_CmsNode], int]:
    children: list[_CmsNode] = []
    seen_data = False
    seen_gcm = False
    while True:
        if limit is None:
            if pos + 2 > len(buf) or (buf[pos] == 0 and buf[pos + 1] == 0):
                if pos + 2 > len(buf) or buf[pos] != 0 or buf[pos + 1] != 0:
                    raise SealError("could not read the sealed dump")
                return children, pos + 2
        elif pos >= limit:
            return children, pos
        if buf[pos] in _CONTENT_TAGS and seen_data and seen_gcm:
            pos = _ciphertext_end(buf, pos, depth + 1, budget)
            if limit is not None and pos > limit:
                raise SealError("could not read the sealed dump")
            continue
        child, nxt = _parse_cms(buf, pos, depth + 1, budget)
        children.append(child)
        if buf.startswith(_DATA_OID_TLV, pos):
            seen_data = True
        if buf[pos] == 0x30 and _GCM_OID_TLV in buf[pos:nxt][:64]:
            seen_gcm = True
        pos = nxt


def cms_sole_recipient(cms: bytes) -> bool:
    """True only when the AuthEnvelopedData has exactly one recipient.

    A hybrid file wraps that one RSA recipient with one ML-KEM-1024 recipient.
    Both secrets are required to open it; the ML-KEM key is not a second CMS recipient.
    """
    from nmr_backup.hybrid import MAGIC, parse_hybrid

    if cms.startswith(MAGIC):
        return parse_hybrid(cms) is not None
    try:
        top, end = _parse_cms(cms, 0)
    except SealError:
        return False
    if end != len(cms) or top.tag != 0x30 or len(top.children) < 2:
        return False
    wrapper = top.children[1]
    if wrapper.tag != 0xA0 or not wrapper.children or wrapper.children[0].tag != 0x30:
        return False
    sets = [child for child in wrapper.children[0].children if child.tag == 0x31]
    return len(sets) == 1 and len(sets[0].children) == 1


def _openssl_bytes(args: list[str], stdin: bytes | None = None) -> bytes:
    done = subprocess.run(
        [openssl_path(), *args],
        input=stdin,
        check=False,
        capture_output=True,
        env=subprocess_env(),
    )
    if done.returncode != 0:
        raise SealError(f"recipient cert check failed: {' '.join(args[:2])}")
    return done.stdout


def load_recipient(path: Path, *, pin: str | None = None) -> Recipient:
    """Validate the recipient certificate. Refuses anything that holds a private key.

    The certificate is read once. Every later openssl call uses those bytes,
    not another read of ``path``.
    """
    if not path.is_file():
        raise SealError(f"recipient cert not found: {path}")
    raw = path.read_bytes()
    if b"PRIVATE KEY" in raw:
        raise SealError("recipient file contains a private key; only the public certificate belongs on this Mac")
    if raw.count(b"-----BEGIN CERTIFICATE-----") != 1:
        raise SealError("recipient file must hold exactly one PEM certificate")
    text = _x509_bytes(raw, "-text")
    bits = re.search(r"Public-Key: \((\d+) bit\)", text)
    if "rsaEncryption" not in text or bits is None or int(bits.group(1)) < MIN_KEY_BITS:
        raise SealError(f"recipient must be an RSA key of at least {MIN_KEY_BITS} bits")
    checkend = subprocess.run(
        [openssl_path(), "x509", "-in", "/dev/stdin", "-noout", "-checkend", str(MIN_VALID_DAYS * 86400)],
        input=raw,
        check=False,
        capture_output=True,
        env=subprocess_env(),
    )
    if checkend.returncode != 0:
        raise SealError(f"recipient cert expires within {MIN_VALID_DAYS} days")
    fp = normalize_fingerprint(_x509_bytes(raw, "-fingerprint", "-sha256").split("=", 1)[-1])
    serial = _x509_bytes(raw, "-serial").strip().split("=", 1)[-1].upper()
    der = _openssl_bytes(["x509", "-in", "/dev/stdin", "-outform", "DER"], stdin=raw)
    pubkey = _openssl_bytes(["x509", "-in", "/dev/stdin", "-noout", "-pubkey"], stdin=raw)
    spki = _openssl_bytes(["pkey", "-pubin", "-outform", "DER"], stdin=pubkey)
    if len(fp) != 64 or not re.fullmatch(r"[0-9A-F]+", serial):
        raise SealError("could not read recipient fingerprint or serial")
    if hashlib.sha256(der).hexdigest() != fp:
        raise SealError("could not read recipient fingerprint or serial")
    issuer, parsed_spki = _issuer_and_spki(der)
    if parsed_spki != spki:
        raise SealError("could not read recipient key")
    if pin and normalize_fingerprint(pin) != fp:
        raise SealError("recipient cert does not match NMR_BACKUP_RECIPIENT_SHA256")
    return Recipient(path=path, sha256=fp, serial=serial, pem=raw, der=der, issuer_der=issuer, spki=spki)


def seal_command(cert_fd: int) -> list[str]:
    return [
        openssl_path(),
        "cms",
        "-encrypt",
        "-binary",
        "-stream",
        "-outform",
        "DER",
        "-recip",
        f"/proc/self/fd/{cert_fd}",
        "-keyopt",
        "rsa_padding_mode:oaep",
        "-keyopt",
        "rsa_oaep_md:sha256",
        "-aes-256-gcm",
    ]


def _der_len(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    body = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def _check_hybrid(data: bytes, recipient: Recipient, plaintext_bytes: int | None) -> None:
    from nmr_backup.hybrid import CIPHERTEXT_LEN, PUBLIC_LEN, load_public_key, parse_hybrid, rsa_modulus_octets

    parsed = parse_hybrid(data)
    if parsed is None:
        raise SealError("sealed dump is not a single CMS value")
    if parsed.cert_der != recipient.der:
        raise SealError("sealed dump is not addressed to the configured recipient")
    if len(parsed.mlkem_public) != PUBLIC_LEN or len(parsed.mlkem_ciphertext) != CIPHERTEXT_LEN:
        raise SealError("sealed dump header is missing ML-KEM-1024")
    if parsed.mlkem_public != load_public_key(recipient.path):
        raise SealError("sealed dump is not addressed to the configured recipient")
    if len(parsed.rsa_ciphertext) != rsa_modulus_octets(recipient.pem):
        raise SealError("sealed dump header is missing rsaesOaep")
    if plaintext_bytes is not None:
        overhead = len(data) - plaintext_bytes
        if overhead <= 0 or overhead >= HEADER_BYTES + 8192 + plaintext_bytes // 50:
            raise SealError(f"sealed dump size is implausible ({len(data)} bytes for {plaintext_bytes} plaintext)")


def _bind_pinned_cert(cms: bytes, der: bytes) -> bytes:
    """Put the pinned certificate in originatorInfo so the header carries the key.

    OpenSSL's KeyTransRecipientInfo carries issuer and serial only. The
    certificate (issuer, serial, and subject public key) is inserted from the
    bytes that were pinned, and decrypt still uses the recipient info.
    """
    certs = bytes([0xA0]) + _der_len(len(der)) + der
    origin = bytes([0xA0]) + _der_len(len(certs)) + certs
    marker = bytes.fromhex("3080020100")
    idx = cms.find(marker)
    if idx < 0 or idx > 64:
        raise SealError("sealed dump is not CMS AuthEnvelopedData")
    insert_at = idx + len(marker)
    return cms[:insert_at] + origin + cms[insert_at:]


def _cert_unchanged(recipient: Recipient) -> None:
    try:
        current = recipient.path.read_bytes()
    except OSError as exc:
        raise SealError("recipient certificate changed after the pin check") from exc
    if current != recipient.pem:
        raise SealError("recipient certificate changed after the pin check")


def _serial_der(serial_hex: str) -> bytes:
    value = bytes.fromhex(serial_hex if len(serial_hex) % 2 == 0 else "0" + serial_hex)
    if value and value[0] & 0x80:
        value = b"\x00" + value
    return b"\x02" + bytes([len(value)]) + value


def _tree_children(
    buf: bytes,
    pos: int,
    limit: int | None,
    depth: int,
    budget: list[int],
) -> tuple[list, int]:
    """Header and trailer nodes only. Encrypted-content chunks are skipped."""
    children: list = []
    seen_data = False
    seen_gcm = False
    while True:
        if limit is None:
            if pos + 2 > len(buf):
                raise SealError("sealed dump is truncated")
            if buf[pos] == 0 and buf[pos + 1] == 0:
                return children, pos + 2
        elif pos >= limit:
            if pos != limit:
                raise SealError("sealed dump is truncated")
            return children, pos
        if buf[pos] in _CONTENT_TAGS and seen_data and seen_gcm:
            budget[0] += 1
            if budget[0] > CMS_NODE_LIMIT:
                raise SealError("sealed dump is too large to verify")
            nxt = _ciphertext_end(buf, pos, depth + 1, budget)
            if limit is not None and nxt > limit:
                raise SealError("sealed dump is truncated")
            children.append((buf[pos], pos, nxt, [], nxt))
            pos = nxt
            continue
        child = _tree(buf, pos, depth + 1, budget)
        children.append(child)
        if buf.startswith(_DATA_OID_TLV, pos):
            seen_data = True
        if buf[pos] == 0x30 and _GCM_OID_TLV in buf[pos:child[4]][:64]:
            seen_gcm = True
        pos = child[4]
        if limit is not None and pos > limit:
            raise SealError("sealed dump is truncated")


def _tree(buf: bytes, offset: int, depth: int, budget: list[int]) -> tuple[int, int, int, list, int]:
    """One BER value. The node cap applies to the header and the trailer, not ciphertext chunks."""
    budget[0] += 1
    if depth > 32 or budget[0] > CMS_NODE_LIMIT or offset + 2 > len(buf):
        raise SealError("sealed dump is too large to verify")
    tag = buf[offset]
    length_byte = buf[offset + 1]
    if length_byte == 0x80:
        if tag & 0x20 == 0:
            raise SealError("sealed dump is truncated")
        children, nxt = _tree_children(buf, offset + 2, None, depth, budget)
        return tag, offset + 2, nxt - 2, children, nxt
    if length_byte < 0x80:
        length = length_byte
        start = offset + 2
    else:
        count = length_byte & 0x7F
        if count == 0 or offset + 2 + count > len(buf):
            raise SealError("sealed dump is truncated")
        start = offset + 2 + count
        length = int.from_bytes(buf[offset + 2:start], "big")
    end = start + length
    if end > len(buf):
        raise SealError("sealed dump is truncated")
    children: list = []
    if tag & 0x20:
        children, pos = _tree_children(buf, start, end, depth, budget)
        if pos != end:
            raise SealError("sealed dump is truncated")
    return tag, start, end, children, end


def _node_oid(buf: bytes, node: tuple) -> bytes | None:
    tag, start, end, _children, _nxt = node
    if tag != 0x06:
        return None
    return buf[start:end]


def _alg_oid(buf: bytes, node: tuple) -> bytes | None:
    if node[0] != 0x30 or not node[3]:
        return None
    return _node_oid(buf, node[3][0])


def _integer(buf: bytes, node: tuple) -> int | None:
    if node[0] != 0x02:
        return None
    raw = buf[node[1]:node[2]]
    if raw[:1] == b"\x00":
        raw = raw[1:]
    if not raw:
        return None
    return int.from_bytes(raw, "big")


def _oaep_is_sha256(buf: bytes, algorithm: tuple) -> bool:
    if algorithm[0] != 0x30 or len(algorithm[3]) < 2:
        return False
    if _node_oid(buf, algorithm[3][0]) != OID_OAEP_VALUE:
        return False
    params = algorithm[3][1]
    if params[0] != 0x30:
        return False
    hash_oid = None
    mgf_oid = None
    for field in params[3]:
        if field[0] not in {0xA0, 0xA1} or not field[3]:
            continue
        ident = field[3][0]
        if field[0] == 0xA0:
            hash_oid = _alg_oid(buf, ident)
        elif _alg_oid(buf, ident) == OID_MGF1_VALUE and len(ident[3]) >= 2:
            mgf_oid = _alg_oid(buf, ident[3][1])
    return hash_oid == OID_SHA256_VALUE and mgf_oid == OID_SHA256_VALUE


def _gcm_params_ok(buf: bytes, algorithm: tuple) -> bool:
    """AES-256-GCM with a 12-byte nonce and a 16-byte tag."""
    if algorithm[0] != 0x30 or len(algorithm[3]) < 2:
        return False
    if _node_oid(buf, algorithm[3][0]) != OID_GCM_VALUE:
        return False
    params = algorithm[3][1]
    if params[0] != 0x30:
        return False
    nonce = [node for node in params[3] if node[0] == 0x04]
    icv = [node for node in params[3] if node[0] == 0x02]
    if len(nonce) != 1 or len(icv) != 1:
        return False
    if nonce[0][2] - nonce[0][1] != 12:
        return False
    return _integer(buf, icv[0]) == 16


def _walk_oaep(data: bytes, nodes: list) -> bool:
    found = False
    for node in nodes:
        tag, _start, _end, kids, _nxt = node
        if tag == 0x30 and kids and _node_oid(data, kids[0]) == OID_OAEP_VALUE:
            if not _oaep_is_sha256(data, node):
                raise SealError("sealed dump OAEP parameters are not SHA-256")
            found = True
        if _walk_oaep(data, kids):
            found = True
    return found


def _require_oaep_and_gcm(data: bytes) -> None:
    """RSA-OAEP-SHA256 (hash and MGF1) and AES-GCM nonce 12, tag 16.

    The GCM parameters are read from the EncryptedContentInfo that belongs to
    AuthEnvelopedData. A second copy inside unauthenticated attributes is ignored.
    """
    tag, _start, _end, children, nxt = _tree(data, 0, 0, [0])
    if tag != 0x30 or nxt != len(data) or len(children) < 2 or children[1][0] != 0xA0:
        raise SealError("sealed dump is not a single CMS value")
    explicit = children[1][3]
    if not explicit or explicit[0][0] != 0x30:
        raise SealError("sealed dump is not a single CMS value")
    fields = explicit[0][3]
    recipients = [node for node in fields if node[0] == 0x31]
    data_oid = _DATA_OID_TLV[2:]
    ecis = [
        node
        for node in fields
        if node[0] == 0x30 and any(_node_oid(data, child) == data_oid for child in node[3])
    ]
    if len(ecis) != 1:
        raise SealError("sealed dump header is missing aes-256-gcm")
    algorithms = [
        child for child in ecis[0][3] if child[0] == 0x30 and _alg_oid(data, child) == OID_GCM_VALUE
    ]
    content = any(child[0] in {0xA0, 0x80, 0x04, 0x24} for child in ecis[0][3])
    if len(algorithms) != 1 or not content or not _gcm_params_ok(data, algorithms[0]):
        raise SealError("sealed dump GCM parameters are not a 12-byte nonce and a 16-byte tag")
    if len(recipients) != 1 or not _walk_oaep(data, recipients):
        raise SealError("sealed dump header is missing rsaesOaep")


def check_sealed(path: Path, recipient: Recipient, plaintext_bytes: int | None = None) -> None:
    """Structure check without the private key.

    A hybrid file must carry this recipient's certificate and ML-KEM-1024 public
    key, with an RSA ciphertext the size of the pinned modulus. An older file
    must be AuthEnvelopedData with RSA-OAEP using SHA-256 for both the hash and
    MGF1, and AES-256-GCM with a 16-byte tag. It must carry this recipient's
    issuer, serial, and subject public key, not the serial alone. PKCS#1 v1.5,
    a SHA-1 OAEP parameter, and a tag length other than 16 are not accepted.
    """
    data = path.read_bytes()
    size = len(data)
    from nmr_backup.hybrid import MAGIC

    if data.startswith(MAGIC):
        _check_hybrid(data, recipient, plaintext_bytes)
        return
    head = data[:HEADER_BYTES]
    if not head.startswith(b"\x30\x80") or OID_AUTH_ENVELOPED not in head[:32]:
        raise SealError("sealed dump is not CMS AuthEnvelopedData")
    if _cms_end(data) != size:
        raise SealError("sealed dump is not a single CMS value")
    _require_oaep_and_gcm(data)
    fingerprint = hashlib.sha256(recipient.der).hexdigest()
    bound = (
        _serial_der(recipient.serial) in head
        and recipient.issuer_der in head
        and recipient.spki in head
        and recipient.der in head
        and fingerprint == recipient.sha256
    )
    if not bound:
        raise SealError("sealed dump is not addressed to the configured recipient")
    if plaintext_bytes is not None:
        overhead = size - plaintext_bytes
        if overhead <= 0 or overhead >= HEADER_BYTES + plaintext_bytes // 50:
            raise SealError(f"sealed dump size is implausible ({size} bytes for {plaintext_bytes} plaintext)")


def _cms_end(buf: bytes, offset: int = 0, depth: int = 0, budget: list[int] | None = None) -> int:
    """Offset just after the DER value at ``offset``. Indefinite lengths included."""
    if budget is None:
        budget = [0]
    budget[0] += 1
    if depth > 32 or budget[0] > CMS_NODE_LIMIT or offset + 2 > len(buf):
        raise SealError("sealed dump is truncated")
    tag = buf[offset]
    length_byte = buf[offset + 1]
    if length_byte == 0x80:
        if tag & 0x20 == 0:
            raise SealError("sealed dump is truncated")
        pos = offset + 2
        seen_data = False
        seen_gcm = False
        while True:
            if pos + 2 > len(buf):
                raise SealError("sealed dump is truncated")
            if buf[pos] == 0 and buf[pos + 1] == 0:
                return pos + 2
            if buf[pos] in _CONTENT_TAGS and seen_data and seen_gcm:
                pos = _ciphertext_end(buf, pos, depth + 1, budget)
                continue
            nxt = _cms_end(buf, pos, depth + 1, budget)
            if buf.startswith(_DATA_OID_TLV, pos):
                seen_data = True
            if buf[pos] == 0x30 and _GCM_OID_TLV in buf[pos:nxt][:64]:
                seen_gcm = True
            pos = nxt
    if length_byte < 0x80:
        end = offset + 2 + length_byte
    else:
        count = length_byte & 0x7F
        if count == 0 or offset + 2 + count > len(buf):
            raise SealError("sealed dump is truncated")
        start = offset + 2 + count
        length = int.from_bytes(buf[offset + 2:start], "big")
        end = start + length
    if end > len(buf):
        raise SealError("sealed dump is truncated")
    return end


def _close(stream) -> None:
    try:
        stream.close()
    except BrokenPipeError:
        pass


def dump_and_seal(
    dump_cmd: list[str],
    dest: Path,
    recipient: Recipient,
    *,
    restore_cmd: list[str] | None = None,
) -> SealedDump:
    """Stream ``dump_cmd`` stdout into openssl (to ``dest``) and, optionally, ``restore_cmd`` stdin.

    openssl reads the pinned certificate bytes from a write-sealed memfd.
    It does not open ``recipient.path`` or a file under ``TMPDIR``.
    """
    if not dest.name.endswith(SEALED_SUFFIX):
        raise SealError(f"sealed dumps end in {SEALED_SUFFIX}")
    _cert_unchanged(recipient)
    # Imported here so seal and hybrid can call each other without a cycle at import time.
    from nmr_backup.hybrid import load_public_key, wrap_cms

    mlkem_public = load_public_key(recipient.path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    partial.unlink(missing_ok=True)
    wrapped: Path | None = None
    digest = hashlib.sha256()
    total = 0
    restore_rc: int | None = None
    try:
        private_tmp = ensure_private_tmp()
        with _sealed_cert_fd(recipient.pem) as cert_fd, partial.open("wb") as out, tempfile.TemporaryFile(dir=private_tmp) as dump_err, tempfile.TemporaryFile(dir=private_tmp) as restore_err:
            child_env = subprocess_env()
            seal = subprocess.Popen(
                seal_command(cert_fd),
                stdin=subprocess.PIPE,
                stdout=out,
                stderr=subprocess.DEVNULL,
                env=child_env,
                pass_fds=(cert_fd,),
            )
            restore = None
            if restore_cmd is not None:
                restore = subprocess.Popen(
                    restore_cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=restore_err,
                    env=child_env,
                )
            dump = None
            restore_open = restore is not None
            seal_broken = False
            dump_rc = seal_rc = -1
            saw_pgdmp = False
            first_chunk = True
            try:
                dump = subprocess.Popen(dump_cmd, stdout=subprocess.PIPE, stderr=dump_err, env=child_env)
                assert dump.stdout is not None and seal.stdin is not None
                while True:
                    chunk = dump.stdout.read(CHUNK)
                    if not chunk:
                        break
                    if first_chunk:
                        saw_pgdmp = chunk.startswith(b"PGDMP")
                        first_chunk = False
                    digest.update(chunk)
                    total += len(chunk)
                    try:
                        seal.stdin.write(chunk)
                    except BrokenPipeError:
                        seal_broken = True
                        dump.kill()
                        break
                    if restore_open:
                        try:
                            restore.stdin.write(chunk)  # type: ignore[union-attr]
                        except BrokenPipeError:
                            restore_open = False
            finally:
                _close(seal.stdin)
                if restore is not None and restore.stdin is not None:
                    _close(restore.stdin)
                if dump is not None:
                    dump_rc = dump.wait()
                seal_rc = seal.wait()
                if restore is not None:
                    restore_rc = restore.wait()
            out.flush()
            os.fsync(out.fileno())
        if dump_rc != 0:
            raise SealError(f"pg_dump failed ({dump_rc})")
        if seal_broken or seal_rc != 0:
            raise SealError(f"openssl cms failed ({seal_rc})")
        if total == 0:
            raise SealError("pg_dump produced no output")
        bound = _bind_pinned_cert(partial.read_bytes(), recipient.der)
        with partial.open("wb") as out:
            out.write(bound)
            out.flush()
            os.fsync(out.fileno())
        check_sealed(partial, recipient, total)
        wrapped = partial.with_name(partial.name + ".hybrid")
        wrapped.write_bytes(wrap_cms(partial.read_bytes(), recipient.pem, recipient.der, mlkem_public))
        partial.unlink()
        os.chmod(wrapped, 0o600)
        check_sealed(wrapped, recipient, total)
        promote_partial(wrapped, dest)
        wrapped = None
    except BaseException:
        partial.unlink(missing_ok=True)
        if wrapped is not None:
            wrapped.unlink(missing_ok=True)
        raise
    return SealedDump(
        path=dest,
        sha256=sha256_file(dest),
        bytes=dest.stat().st_size,
        plaintext_sha256=digest.hexdigest(),
        plaintext_bytes=total,
        restore_rc=restore_rc,
        plaintext_was_pgdmp=saw_pgdmp,
    )


def encryption_manifest(recipient: Recipient, sealed: SealedDump) -> dict[str, object]:
    return {
        "scheme": SCHEME,
        "recipient_sha256": recipient.sha256,
        "recipient_serial": recipient.serial,
        "plaintext_sha256": sealed.plaintext_sha256,
        "plaintext_bytes": sealed.plaintext_bytes,
    }
