"""Verify a sealed dump against one pinned certificate. No private key.

A header that merely names the CMS algorithms is not enough. The file has to
be one AES-256-GCM AuthEnvelopedData value with exactly one KeyTransRecipientInfo
using RSAES-OAEP with SHA-256. id-envelopedData is not a seal. The recipient
identifier is the pinned certificate's issuer and serial, or its subject key
identifier, and the encrypted key has to be the size of that certificate's RSA
modulus. The pinned SubjectPublicKeyInfo has to be in the dump. A certificate
pasted into originatorInfo does not by itself name the recipient.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import stat
import time
from pathlib import Path


class CmsVerifyError(ValueError):
    pass


class BudgetExhausted(Exception):
    """The page request used its shared time or work budget."""


def certificate_der(pem: bytes) -> bytes:
    start = pem.find(b"-----BEGIN CERTIFICATE-----")
    end = pem.find(b"-----END CERTIFICATE-----")
    if start < 0 or end < start:
        raise CmsVerifyError("not a certificate")
    body = b"".join(line.strip() for line in pem[start:end].splitlines()[1:])
    try:
        der = base64.b64decode(body, validate=True)
    except ValueError as exc:
        raise CmsVerifyError("not a certificate") from exc
    if not der or der[0] != 0x30:
        raise CmsVerifyError("not a certificate")
    return der


def fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def normalize_fingerprint(value: str) -> str:
    return re.sub(r"[^0-9a-f]", "", value.lower())


def pin_fingerprint(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    if len(lines) != 1:
        raise CmsVerifyError("pin is not one fingerprint")
    value = normalize_fingerprint(lines[0])
    if len(value) != 64:
        raise CmsVerifyError("pin is not one fingerprint")
    return value


_OID_AUTH = bytes.fromhex("2a864886f70d0109100117")
_OID_DATA = bytes.fromhex("2a864886f70d010701")
_OID_AES_GCM = bytes.fromhex("60864801650304012e")
_OID_OAEP = bytes.fromhex("2a864886f70d010107")
_OID_SHA256 = bytes.fromhex("608648016503040201")
_OID_SKI = bytes.fromhex("0603551d0e")
_OID_SHA1 = bytes.fromhex("2b0e03021a")
_OID_MGF1 = bytes.fromhex("2a864886f70d010108")
_MAX_DEPTH = 32
# Kept so older tests can still see the name. It is not a size ceiling.
CMS_PARSE_LIMIT = 64 * 1024 * 1024
CMS_NODE_LIMIT = 4096
CMS_CHUNK_LIMIT = 500_000
# Per file, not per request. Raised from 1 second so a seal at the chunk cap
# can be header-walked. The write path keeps its own 1 second budget.
CMS_TIME_BUDGET_SECONDS = 8.0
# Full magics only. A two-byte gzip or any zlib window matches real ciphertext
# often enough that neither is used. Zlib is not checked at all.
_PLAINTEXT_PREFIXES = (
    b"PGDMP",
    b"PostgreSQL database dump",
    b"PostgreSQL database cluster dump",
    b"-- PostgreSQL",
    b"INSERT ",
    b"CREATE ",
    b"COPY ",
    b"SET ",
    b"SELECT ",
    b"\\connect",
    b"UEdETV",  # base64("PGDMP")
    b"\x1f\x8b\x08",  # gzip, CM = deflate
    b"\xfd7zXZ\x00",  # xz
    b"\x28\xb5\x2f\xfd",  # zstd
    b"\x04\x22\x4d\x18",  # lz4 frame
    b"PK\x03\x04",  # zip local
    b"PK\x05\x06",  # zip end of central directory
    b"PK\x07\x08",  # zip spanning
    b"7z\xbc\xaf'\x1c",  # 7z
    b"\xff\x06\x00\x00sNaPpY",  # snappy frame
)
# Bytes the page may actually read from one file. Ciphertext is seeked past.
# 500,000 chunks is the write-path maximum. A short header per chunk, plus the
# pinned-key window, fits in 8 MiB, so a seal check_sealed accepts still reads
# as sealed here.
PAGE_READ_CAP = 8 * 1024 * 1024
_DATA_OID_TLV = bytes.fromhex("06092a864886f70d010701")
_GCM_OID_TLV = bytes.fromhex("060960864801650304012e")
_CONTENT_TAGS = {0x04, 0x24, 0x80, 0xA0}


class FileBudget(list):
    """Per-file counters plus the request deadline those counters have to honour."""

    def __init__(self, deadline_ms: int, page: object | None) -> None:
        super().__init__([0, 0, int(time.monotonic() * 1000)])
        self.deadline_ms = deadline_ms
        self.page = page


def new_file_budget(page: object | None = None) -> FileBudget:
    """Node count, chunk count, and the start of this one file, in ms.

    A fresh budget per file keeps one junk file from starving the real seals.
    ``deadline_ms`` is this file's 8 seconds or the request deadline, whichever
    is sooner, so a parser cannot run past the request cap.
    """
    now_ms = int(time.monotonic() * 1000)
    deadline_ms = now_ms + int(CMS_TIME_BUDGET_SECONDS * 1000)
    if page is not None:
        deadline_ms = min(deadline_ms, int(page.deadline * 1000))
    return FileBudget(deadline_ms, page)


def _payload_is_plaintext(payload: bytes) -> bool:
    """True when a ciphertext chunk starts like a dump, a compressed dump, or text.

    Magics are the full frame headers. A 16-byte random prefix does not match.
    The text check needs at least 24 bytes, so it does not apply to a short sample.
    """
    if payload.startswith(_PLAINTEXT_PREFIXES):
        return True
    if len(payload) >= 4 and payload.startswith(b"BZh") and 0x31 <= payload[3] <= 0x39:
        return True
    sample = payload[:64]
    if len(sample) < 24:
        return False
    printable = sum(byte in (9, 10, 13) or 32 <= byte <= 126 for byte in sample)
    return printable * 10 >= len(sample) * 9


def _chunk_prefix(buf: bytes, start: int, end: int, size: int = 64) -> bytes:
    """First bytes of a chunk. Never materialises the rest of the payload."""
    if end <= start:
        return b""
    stop = start + size if end - start > size else end
    return buf[start:stop]


def _note_node(budget: list[int]) -> None:
    if not budget:
        budget.append(0)
    budget[0] += 1
    page = getattr(budget, "page", None)
    if page is not None:
        page.note_nodes(1)


def _note_chunk(budget: list[int]) -> None:
    if len(budget) < 3:
        budget.append(0)
        budget.append(int(time.monotonic() * 1000))
    budget[1] += 1
    page = getattr(budget, "page", None)
    if page is not None:
        page.note_chunks(1)
    if budget[1] > CMS_CHUNK_LIMIT:
        raise BudgetExhausted("too large")
    now_ms = time.monotonic() * 1000
    if now_ms - budget[2] > CMS_TIME_BUDGET_SECONDS * 1000:
        raise BudgetExhausted("too large")
    deadline_ms = getattr(budget, "deadline_ms", None)
    if deadline_ms is not None and now_ms > deadline_ms:
        if page is not None:
            page.check()
        raise BudgetExhausted("too large")


class FileWindow:
    """Random access to a file that does not load the ciphertext.

    ``stat`` is taken from the open fd. Slices larger than a header field are
    refused. Sequential tiny reads (empty ``04 00`` chunks) share one read;
    a 4KB ciphertext chunk is seeked past and not read.
    """

    SLICE_CAP = 64 * 1024

    def __init__(self, path: Path, page: object | None = None):
        self._page = page
        if page is not None:
            page.check()
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise OSError("not a regular file")
            self._size = info.st_size
            self._fh = os.fdopen(fd, "rb")
        except (OSError, MemoryError):
            os.close(fd)
            raise
        self._read = 0
        self._cache = b""
        self._cache_at = 0

    def _account(self, count: int) -> None:
        self._read += count
        page = self._page
        if page is not None and count:
            page.note_bytes(count)

    def close(self) -> None:
        self._fh.close()

    def __enter__(self) -> "FileWindow":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def __len__(self) -> int:
        return self._size

    def __getitem__(self, item: int | slice) -> int | bytes:
        if isinstance(item, int):
            if item < 0:
                item += self._size
            if item < 0 or item >= self._size:
                raise IndexError(item)
            return self._read_at(item, 1)[0]
        if not isinstance(item, slice) or item.step not in (None, 1):
            raise CmsVerifyError("truncated")
        start, stop, _step = item.indices(self._size)
        if stop <= start:
            return b""
        if stop - start > self.SLICE_CAP:
            raise CmsVerifyError("too large")
        return self._read_at(start, stop - start)

    def _read_at(self, offset: int, size: int) -> bytes:
        try:
            cache_end = self._cache_at + len(self._cache)
            if self._cache and self._cache_at <= offset and offset + size <= cache_end:
                rel = offset - self._cache_at
                return self._cache[rel : rel + size]
            fetch = size
            # Batch a short run of header tags. 64 bytes is the plaintext
            # sample and stops short of a 4KB ciphertext chunk.
            if size <= 8:
                fetch = min(64, self._size - offset)
            if self._read + fetch > PAGE_READ_CAP:
                fetch = size
            if self._read + fetch > PAGE_READ_CAP:
                raise BudgetExhausted("too large")
            self._fh.seek(offset)
            data = self._fh.read(fetch)
            if len(data) < size:
                raise CmsVerifyError("truncated")
            self._account(len(data))
            self._cache = data
            self._cache_at = offset
            return data[:size]
        except (BudgetExhausted, CmsVerifyError):
            raise
        except (OSError, MemoryError) as exc:
            raise CmsVerifyError("unreadable") from exc

    def startswith(self, prefix: bytes | tuple[bytes, ...], start: int = 0) -> bool:
        if isinstance(prefix, tuple):
            return any(self.startswith(item, start) for item in prefix)
        return self[start : start + len(prefix)] == prefix

    def __contains__(self, needle: object) -> bool:
        if not isinstance(needle, (bytes, bytearray)) or not needle:
            return False
        # The pinned key is in the header (sidecar) or the trailing certificate.
        # Do not scan ciphertext.
        needle_bytes = bytes(needle)
        head = self._read_at(0, min(self._size, 256 * 1024))
        if needle_bytes in head:
            return True
        if self._size <= 256 * 1024:
            return False
        tail_at = self._size - 256 * 1024
        tail = self._read_at(tail_at, 256 * 1024)
        return needle_bytes in tail


def _ber_header(buf: bytes, offset: int) -> tuple[int, int, int, bool]:
    if offset + 2 > len(buf):
        raise CmsVerifyError("truncated")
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
            raise CmsVerifyError("truncated")
        start = offset + 2 + count
        end = start + int.from_bytes(buf[offset + 2:start], "big")
    if end > len(buf) or end < start:
        raise CmsVerifyError("truncated")
    return tag, start, end, False


def _ciphertext_end(buf: bytes, offset: int, depth: int, budget: list[int]) -> int:
    """End offset of encrypted content that is definite or constructed 04 chunks.

    The first non-empty chunk must not start with a dump, a compressed dump,
    or text. Empty content is rejected. Each chunk counts toward the work budget.
    """
    if depth > _MAX_DEPTH:
        raise CmsVerifyError("too deep")
    tag, start, end, indefinite = _ber_header(buf, offset)
    if tag not in _CONTENT_TAGS:
        raise CmsVerifyError("encrypted content is not ciphertext")
    if tag in {0x04, 0x80}:
        if indefinite:
            raise CmsVerifyError("encrypted content is not ciphertext")
        if start == end or _payload_is_plaintext(_chunk_prefix(buf, start, end)):
            raise CmsVerifyError("encrypted content is plaintext")
        _note_chunk(budget)
        return end
    pos = start
    limit = None if indefinite else end
    saw = False
    while True:
        if limit is None:
            if pos + 2 > len(buf):
                raise CmsVerifyError("truncated")
            if buf[pos] == 0 and buf[pos + 1] == 0:
                if not saw:
                    raise CmsVerifyError("encrypted content is empty")
                return pos + 2
        elif pos == limit:
            if not saw:
                raise CmsVerifyError("encrypted content is empty")
            return pos
        elif pos > limit:
            raise CmsVerifyError("truncated")
        child_tag, child_start, child_end, child_indefinite = _ber_header(buf, pos)
        if child_tag != 0x04 or child_indefinite:
            raise CmsVerifyError("encrypted content is not ciphertext")
        if child_start != child_end:
            if not saw and _payload_is_plaintext(_chunk_prefix(buf, child_start, child_end)):
                raise CmsVerifyError("encrypted content is plaintext")
            saw = True
        _note_chunk(budget)
        pos = child_end


def _constructed_children(
    buf: bytes,
    pos: int,
    limit: int | None,
    depth: int,
    budget: list[int],
) -> tuple[list, int]:
    """Children of one constructed value. Encrypted-content chunks are skipped."""
    children: list = []
    seen_data = False
    seen_gcm = False
    while True:
        if limit is None:
            if pos + 2 > len(buf):
                raise CmsVerifyError("truncated")
            if buf[pos] == 0 and buf[pos + 1] == 0:
                return children, pos + 2
        elif pos >= limit:
            if pos != limit:
                raise CmsVerifyError("truncated")
            return children, pos
        tag = buf[pos]
        if tag in _CONTENT_TAGS and seen_data and seen_gcm:
            _note_node(budget)
            if budget[0] > CMS_NODE_LIMIT:
                raise CmsVerifyError("too large")
            nxt = _ciphertext_end(buf, pos, depth + 1, budget)
            if limit is not None and nxt > limit:
                raise CmsVerifyError("truncated")
            children.append((tag, pos, nxt, [], nxt))
            pos = nxt
            continue
        child = _tlv(buf, pos, depth + 1, budget)
        children.append(child)
        if buf.startswith(_DATA_OID_TLV, pos):
            seen_data = True
        if buf[pos] == 0x30 and _GCM_OID_TLV in buf[pos : pos + 64]:
            seen_gcm = True
        pos = child[4]
        if limit is not None and pos > limit:
            raise CmsVerifyError("truncated")


def _tlv(
    buf: bytes,
    offset: int,
    depth: int = 0,
    budget: list[int] | None = None,
) -> tuple[int, int, int, list, int]:
    """Return tag, value start, value end, children, and the offset after this value.

    The header and the trailer count toward the node cap. The encrypted-content
    octets are skipped by their declared length, so a multi-megabyte ciphertext
    does not build one node per chunk.
    """
    if budget is None:
        budget = [0]
    _note_node(budget)
    if depth > _MAX_DEPTH:
        raise CmsVerifyError("too deep")
    if budget[0] > CMS_NODE_LIMIT:
        raise BudgetExhausted("too large")
    if offset + 2 > len(buf):
        raise CmsVerifyError("truncated")
    tag = buf[offset]
    length_byte = buf[offset + 1]
    if length_byte == 0x80:
        if tag & 0x20 == 0:
            raise CmsVerifyError("truncated")
        children, nxt = _constructed_children(buf, offset + 2, None, depth, budget)
        return tag, offset + 2, nxt - 2, children, nxt
    if length_byte < 0x80:
        length = length_byte
        start = offset + 2
    else:
        count = length_byte & 0x7F
        if count == 0 or offset + 2 + count > len(buf):
            raise CmsVerifyError("truncated")
        start = offset + 2 + count
        length = int.from_bytes(buf[offset + 2:start], "big")
    end = start + length
    if end > len(buf):
        raise CmsVerifyError("truncated")
    children: list = []
    if tag & 0x20:
        children, pos = _constructed_children(buf, start, end, depth, budget)
        if pos != end:
            raise CmsVerifyError("truncated")
    return tag, start, end, children, end


def _oid(buf: bytes, node: tuple) -> bytes | None:
    tag, start, end, _children, _nxt = node
    if tag != 0x06:
        return None
    return buf[start:end]


def _alg_oid(buf: bytes, node: tuple) -> bytes | None:
    """OID inside an AlgorithmIdentifier SEQUENCE."""
    if node[0] != 0x30 or not node[3]:
        return None
    return _oid(buf, node[3][0])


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
    """RSAES-OAEP whose hash and MGF1 hash are both explicitly SHA-256.

    A missing parameter is the SHA-1 default. SHA-1 in either position, or
    SHA-256 in only one of them, is rejected. The OIDs have to be the
    algorithm identifiers, not a substring of the parameter bytes.
    """
    if algorithm[0] != 0x30 or len(algorithm[3]) < 2:
        return False
    if _oid(buf, algorithm[3][0]) != _OID_OAEP:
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
        elif _alg_oid(buf, ident) == _OID_MGF1 and len(ident[3]) >= 2:
            mgf_oid = _alg_oid(buf, ident[3][1])
    return hash_oid == _OID_SHA256 and mgf_oid == _OID_SHA256 and hash_oid != _OID_SHA1


def _gcm_params_ok(buf: bytes, algorithm: tuple) -> bool:
    """AES-256-GCM with a 12-byte nonce and a 16-byte tag. 12 and 4 are rejected."""
    if algorithm[0] != 0x30 or len(algorithm[3]) < 2:
        return False
    if _oid(buf, algorithm[3][0]) != _OID_AES_GCM:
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


def _auth_fields(children: list) -> list | None:
    """Direct fields of AuthEnvelopedData. Unauthenticated attributes are not expanded."""
    if len(children) < 2 or children[1][0] != 0xA0 or not children[1][3]:
        return None
    auth = children[1][3][0]
    if auth[0] != 0x30:
        return None
    return auth[3]


def _real_eci(buf: bytes, fields: list) -> tuple | None:
    """The EncryptedContentInfo that is a field of AuthEnvelopedData, not a decoy."""
    found = None
    for node in fields:
        if node[0] != 0x30:
            continue
        if not any(_oid(buf, child) == _OID_DATA for child in node[3]):
            continue
        if found is not None:
            return None
        found = node
    return found


def _eci_gcm_ok(buf: bytes, eci: tuple) -> bool:
    """True when this EncryptedContentInfo's own algorithm is AES-256-GCM."""
    algorithms = [
        child for child in eci[3] if child[0] == 0x30 and _alg_oid(buf, child) == _OID_AES_GCM
    ]
    content = any(child[0] in {0xA0, 0x80, 0x04, 0x24} for child in eci[3])
    return len(algorithms) == 1 and content and _gcm_params_ok(buf, algorithms[0])


def _has_encrypted_content(buf: bytes, nodes: list) -> bool:
    """True for the real EncryptedContentInfo. A copy inside unauth attributes is ignored."""
    fields = _auth_fields(nodes)
    if fields is None:
        return False
    eci = _real_eci(buf, fields)
    return eci is not None and _eci_gcm_ok(buf, eci)


def _elements(buf: bytes, start: int, end: int) -> list[tuple[int, int]]:
    items: list[tuple[int, int]] = []
    pos = start
    while pos < end:
        if pos + 1 < len(buf) and buf[pos] == 0 and buf[pos + 1] == 0:
            break
        _tag, _value_start, _value_end, _children, nxt = _tlv(buf, pos)
        items.append((pos, nxt))
        pos = nxt
    return items


def _certificate_identity(der: bytes) -> tuple[bytes, bytes, bytes] | None:
    """Issuer, serial, and subjectPublicKeyInfo TLVs from one certificate."""
    try:
        tag, start, end, _children, nxt = _tlv(der, 0)
        if tag != 0x30 or nxt != len(der):
            return None
        tbs_items = _elements(der, start, end)
        if not tbs_items:
            return None
        tbs_tag, tbs_start, tbs_end, _tbs_children, _tbs_nxt = _tlv(der, tbs_items[0][0])
        if tbs_tag != 0x30:
            return None
        fields = _elements(der, tbs_start, tbs_end)
        index = 0
        if fields and _tlv(der, fields[0][0])[0] == 0xA0:
            index = 1
        serial_at, issuer_at, spki_at = index, index + 2, index + 5
        if spki_at >= len(fields):
            return None
        if _tlv(der, fields[serial_at][0])[0] != 0x02:
            return None
        if _tlv(der, fields[issuer_at][0])[0] != 0x30:
            return None
        if _tlv(der, fields[spki_at][0])[0] != 0x30:
            return None
    except CmsVerifyError:
        return None
    serial = der[fields[serial_at][0]:fields[serial_at][1]]
    issuer = der[fields[issuer_at][0]:fields[issuer_at][1]]
    spki = der[fields[spki_at][0]:fields[spki_at][1]]
    return issuer, serial, spki


def _sole_recipient_value(dump: bytes, wrapper: tuple) -> bytes | None:
    """Value bytes of the one RecipientInfo. More than one recipient is a no."""
    tag, _start, _end, children, _nxt = wrapper
    if tag != 0xA0 or not children or children[0][0] != 0x30:
        return None
    sets = [child for child in children[0][3] if child[0] == 0x31]
    if len(sets) != 1 or len(sets[0][3]) != 1 or sets[0][3][0][0] != 0x30:
        return None
    info = sets[0][3][0]
    return dump[info[1]:info[2]]


def _cms_value(dump: bytes, budget: list[int] | None = None) -> tuple[bytes, list] | None:
    """Outer content-type OID and top-level children, when the file is one CMS value."""
    if budget is None:
        budget = [0]
    if not dump.startswith(b"\x30"):
        return None
    try:
        tag, _start, _end, children, nxt = _tlv(dump, 0, budget=budget)
    except BudgetExhausted:
        raise
    except (CmsVerifyError, RecursionError, MemoryError):
        return None
    if tag != 0x30 or nxt != len(dump) or len(children) < 2:
        return None
    oid = _oid(dump, children[0])
    if oid is None:
        return None
    return oid, children


def certificate_ski(der: bytes) -> bytes | None:
    """Subject key identifier bytes from the certificate, when the extension exists."""
    idx = der.find(_OID_SKI)
    if idx < 0:
        return None
    pos = idx + len(_OID_SKI)
    try:
        if pos < len(der) and der[pos] == 0x01:
            _tag, _start, _end, _children, pos = _tlv(der, pos)
        tag, start, end, _children, _nxt = _tlv(der, pos)
    except CmsVerifyError:
        return None
    if tag != 0x04:
        return None
    value = der[start:end]
    if value[:1] == b"\x04":
        try:
            inner_tag, inner_start, inner_end, _inner_children, _inner_nxt = _tlv(value, 0)
        except CmsVerifyError:
            return value
        if inner_tag == 0x04:
            return value[inner_start:inner_end]
    return value


def _rsa_modulus_octets(spki: bytes) -> int | None:
    """RSA modulus size in bytes, from a SubjectPublicKeyInfo TLV."""
    try:
        tag, start, end, _children, nxt = _tlv(spki, 0)
        if tag != 0x30 or nxt != len(spki):
            return None
        fields = _elements(spki, start, end)
        if len(fields) < 2:
            return None
        bit_tag, bit_start, bit_end, _bit_children, _bit_nxt = _tlv(spki, fields[1][0])
        if bit_tag != 0x03 or bit_start >= bit_end:
            return None
        rsa = spki[bit_start + 1:bit_end]
        rsa_tag, rsa_start, _rsa_end, _rsa_children, _rsa_nxt = _tlv(rsa, 0)
        if rsa_tag != 0x30:
            return None
        mod_tag, mod_start, mod_end, _mod_children, _mod_nxt = _tlv(rsa, rsa_start)
    except CmsVerifyError:
        return None
    if mod_tag != 0x02 or mod_start >= mod_end:
        return None
    modulus = rsa[mod_start:mod_end]
    if modulus[:1] == b"\x00":
        modulus = modulus[1:]
    return len(modulus) or None


def _keytrans_matches(
    recipient: bytes,
    issuer: bytes,
    serial: bytes,
    ski: bytes | None,
    modulus_octets: int | None,
) -> bool:
    """True for one KeyTransRecipientInfo using RSAES-OAEP-SHA256 for this key.

    The recipient identifier is issuer-and-serial or a subject key identifier
    equal to the pinned certificate's. The encrypted key must be the size of
    that certificate's RSA modulus, so a key of a different size cannot pass
    by borrowing the identifier. PKCS#1 v1.5 is rejected.
    """
    try:
        items = _elements(recipient, 0, len(recipient))
    except CmsVerifyError:
        return False
    if len(items) != 4 or recipient[items[0][0]] != 0x02:
        return False
    if recipient[items[2][0]] != 0x30 or recipient[items[3][0]] != 0x04:
        return False
    try:
        algorithm = _tlv(recipient, items[2][0])
    except CmsVerifyError:
        return False
    if not _oaep_is_sha256(recipient, algorithm):
        return False
    try:
        _tag, key_start, key_end, _key_children, _key_nxt = _tlv(recipient, items[3][0])
    except CmsVerifyError:
        return False
    if modulus_octets is None or key_end - key_start != modulus_octets:
        return False
    rid = recipient[items[1][0]]
    if rid == 0x30:
        name_and_serial = recipient[items[1][0]:items[1][1]]
        return issuer in name_and_serial and serial in name_and_serial
    if rid == 0x80:
        try:
            _tag, start, end, _children, _nxt = _tlv(recipient, items[1][0])
        except CmsVerifyError:
            return False
        return ski is not None and recipient[start:end] == ski
    return False


def cms_is_auth_enveloped(dump: bytes, budget: list[int] | None = None) -> bool:
    """True when the file is one AuthEnvelopedData value with AES-256-GCM."""
    parsed = _cms_value(dump, budget)
    if parsed is None or parsed[0] != _OID_AUTH:
        return False
    return _has_encrypted_content(dump, parsed[1])


_HYBRID_MAGIC = b"NMHB"
_HYBRID_PUBLIC = 1568
_HYBRID_CIPHERTEXT = 1568


def _starts_hybrid(dump: bytes) -> bool:
    try:
        return len(dump) >= 4 and dump[:4] == _HYBRID_MAGIC
    except (CmsVerifyError, IndexError, OSError, MemoryError):
        return False


def _hybrid_layout(dump: bytes) -> tuple[bytes, int] | None:
    """Embedded certificate and RSA ciphertext length, or None.

    The first bytes of the AES body are read so a hybrid shell whose body
    starts with a dump or SQL is not treated as sealed. A file with bytes
    after the declared body is not a hybrid container.
    """
    try:
        if not _starts_hybrid(dump) or dump[4:5] != b"\x01":
            return None
        kem = dump[5:7]
        cert_len_raw = dump[7:9]
        if len(kem) != 2 or len(cert_len_raw) != 2 or int.from_bytes(kem, "big") != 1024:
            return None
        cert_len = int.from_bytes(cert_len_raw, "big")
        if cert_len <= 0:
            return None
        cert = dump[9 : 9 + cert_len]
        if len(cert) != cert_len:
            return None
        pos = 9 + cert_len
        if len(dump[pos : pos + _HYBRID_PUBLIC]) != _HYBRID_PUBLIC:
            return None
        pos += _HYBRID_PUBLIC
        if len(dump[pos : pos + _HYBRID_CIPHERTEXT]) != _HYBRID_CIPHERTEXT:
            return None
        pos += _HYBRID_CIPHERTEXT
        rsa_len_raw = dump[pos : pos + 2]
        if len(rsa_len_raw) != 2:
            return None
        rsa_len = int.from_bytes(rsa_len_raw, "big")
        if rsa_len < 256:
            return None
        pos += 2 + rsa_len
        body_len_raw = dump[pos : pos + 4]
        if len(body_len_raw) != 4:
            return None
        body_len = int.from_bytes(body_len_raw, "big")
        if body_len < 16:
            return None
        pos += 4 + 12
        if len(dump) != pos + body_len:
            return None
        prefix = dump[pos : pos + min(64, body_len)]
        if _payload_is_plaintext(prefix):
            return None
        return cert, rsa_len
    except (CmsVerifyError, IndexError, OSError, MemoryError, ValueError):
        return None


def is_cms_container(dump: bytes, budget: list[int] | None = None) -> bool:
    """True when the file is one encrypted CMS value with a single recipient.

    A hybrid ML-KEM-1024 wrap of that CMS counts. The check does not decide
    that the recipient is the pinned certificate.
    """
    if _starts_hybrid(dump):
        if _hybrid_layout(dump) is None:
            return False
        if budget is not None:
            _note_chunk(budget)
        return True
    parsed = _cms_value(dump, budget)
    if parsed is None or parsed[0] != _OID_AUTH:
        return False
    _oid_value, children = parsed
    if not _has_encrypted_content(dump, children):
        return False
    return _sole_recipient_value(dump, children[1]) is not None


def file_is_cms_container(path: Path, budget: list[int]) -> bool:
    """CMS check that seeks past ciphertext instead of reading it."""
    with FileWindow(path, page=getattr(budget, "page", None)) as window:
        return is_cms_container(window, budget)


def file_matches_pinned_cert(path: Path, der: bytes, budget: list[int]) -> bool:
    """Pinned-recipient check that seeks past ciphertext instead of reading it."""
    with FileWindow(path, page=getattr(budget, "page", None)) as window:
        return dump_matches_pinned_cert(window, der, budget)


def dump_matches_pinned_cert(dump: bytes, der: bytes, budget: list[int] | None = None) -> bool:
    """True when ``dump`` is one AES-256-GCM AuthEnvelopedData for this certificate.

    The file has to span one id-ct-authEnvelopedData value. id-envelopedData is
    rejected. Exactly one KeyTransRecipientInfo is required, using RSAES-OAEP
    with SHA-256, and its encrypted key must be the size of the pinned RSA
    modulus. The recipient identifier is the certificate's issuer and serial,
    or a subject key identifier equal to the certificate's. The pinned
    SubjectPublicKeyInfo has to be in the dump. A certificate pasted into
    originatorInfo is not the recipient by itself. PKCS#1 v1.5 is not accepted.
    """
    if _starts_hybrid(dump):
        layout = _hybrid_layout(dump)
        if layout is None:
            return False
        if budget is not None:
            _note_chunk(budget)
        cert, rsa_len = layout
        identity = _certificate_identity(der)
        if identity is None or cert != der:
            return False
        return rsa_len == _rsa_modulus_octets(identity[2])
    identity = _certificate_identity(der)
    parsed = _cms_value(dump, budget)
    if identity is None or parsed is None or parsed[0] != _OID_AUTH:
        return False
    issuer, serial, spki = identity
    if spki not in dump:
        return False
    _oid_value, children = parsed
    if not _has_encrypted_content(dump, children):
        return False
    recipient = _sole_recipient_value(dump, children[1])
    if recipient is None:
        return False
    return _keytrans_matches(recipient, issuer, serial, certificate_ski(der), _rsa_modulus_octets(spki))
