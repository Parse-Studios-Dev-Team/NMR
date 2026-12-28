"""ML-KEM-1024 combined with the existing RSA-OAEP CMS seal.

The file is ``NMHB`` plus a header, then AES-256-GCM over the unchanged OpenSSL CMS
bytes. The content key is HKDF-SHA256 of the ML-KEM shared secret concatenated
with a second secret that only the RSA-3072 recipient can open. Either secret
alone is not the content key. A file that is still raw CMS decrypts with the
RSA key only.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM1024PrivateKey, MLKEM1024PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"NMHB"
VERSION = 1
KEM_ID = 1024
PUBLIC_LEN = 1568
CIPHERTEXT_LEN = 1568
NONCE_LEN = 12
TAG_LEN = 16
SEED_LEN = 64
_KDF_SALT = b"nmr-backup-hybrid-v1"
_KDF_INFO = b"nmr-backup-cek-v1"


class HybridSealError(RuntimeError):
    """Raised as SealError once that class is loaded."""


def _error(message: str) -> HybridSealError:
    from nmr_backup.seal import SealError

    return SealError(message)


def public_key_path(cert: Path) -> Path:
    override = os.environ.get("NMR_BACKUP_MLKEM_PUB", "").strip()
    if override:
        return Path(override)
    return cert.with_name(cert.stem + ".mlkem1024.pub")


def seed_path_for_key(key: Path) -> Path:
    override = os.environ.get("NMR_BACKUP_MLKEM_SEED", "").strip()
    if override:
        return Path(override)
    return key.with_name(key.stem + ".mlkem1024.seed")


def load_public_key(cert: Path) -> bytes:
    path = public_key_path(cert)
    if not path.is_file():
        raise _error(
            f"refusing to seal without an ML-KEM-1024 public key at {path.name}; "
            "RSA-only backup encryption is no longer accepted"
        )
    raw = path.read_bytes()
    if len(raw) != PUBLIC_LEN:
        raise _error("refusing to seal: ML-KEM-1024 public key has the wrong length")
    try:
        MLKEM1024PublicKey.from_public_bytes(raw)
    except ValueError as exc:
        raise _error("refusing to seal: ML-KEM-1024 public key is not a valid key") from exc
    return raw


def install_test_recipient_kem(cert: Path) -> Path:
    """Write a throwaway ML-KEM-1024 key beside a test certificate. Not for production."""
    private = MLKEM1024PrivateKey.generate()
    public = private.public_key().public_bytes_raw()
    seed = private.private_bytes_raw()
    public_key_path(cert).write_bytes(public)
    seed_file = cert.with_name(cert.stem + ".mlkem1024.seed")
    seed_file.write_bytes(seed)
    os.chmod(seed_file, 0o600)
    return seed_file


@dataclass(frozen=True)
class HybridHeader:
    header: bytes
    cert_der: bytes
    mlkem_public: bytes
    mlkem_ciphertext: bytes
    rsa_ciphertext: bytes
    nonce: bytes
    body_len: int
    body: bytes


def _pack(
    cert_der: bytes,
    mlkem_public: bytes,
    mlkem_ciphertext: bytes,
    rsa_ciphertext: bytes,
    body_len: int,
    nonce: bytes,
) -> bytes:
    if len(cert_der) > 65535 or len(rsa_ciphertext) > 65535:
        raise _error("recipient certificate is too large to wrap")
    return b"".join(
        (
            MAGIC,
            bytes((VERSION,)),
            struct.pack(">H", KEM_ID),
            struct.pack(">H", len(cert_der)),
            cert_der,
            mlkem_public,
            mlkem_ciphertext,
            struct.pack(">H", len(rsa_ciphertext)),
            rsa_ciphertext,
            struct.pack(">I", body_len),
            nonce,
        )
    )


def parse_hybrid(data: bytes) -> HybridHeader | None:
    if len(data) < 4 or data[:4] != MAGIC:
        return None
    try:
        version = data[4]
        kem_id = struct.unpack_from(">H", data, 5)[0]
        cert_len = struct.unpack_from(">H", data, 7)[0]
        cursor = 9
        cert_der = data[cursor : cursor + cert_len]
        cursor += cert_len
        mlkem_public = data[cursor : cursor + PUBLIC_LEN]
        cursor += PUBLIC_LEN
        mlkem_ciphertext = data[cursor : cursor + CIPHERTEXT_LEN]
        cursor += CIPHERTEXT_LEN
        rsa_len = struct.unpack_from(">H", data, cursor)[0]
        cursor += 2
        rsa_ciphertext = data[cursor : cursor + rsa_len]
        cursor += rsa_len
        body_len = struct.unpack_from(">I", data, cursor)[0]
        cursor += 4
        nonce = data[cursor : cursor + NONCE_LEN]
        cursor += NONCE_LEN
    except struct.error:
        return None
    if (
        version != VERSION
        or kem_id != KEM_ID
        or len(cert_der) != cert_len
        or len(mlkem_public) != PUBLIC_LEN
        or len(mlkem_ciphertext) != CIPHERTEXT_LEN
        or len(rsa_ciphertext) != rsa_len
        or rsa_len < 256
        or len(nonce) != NONCE_LEN
        or body_len < TAG_LEN
        or cursor + body_len != len(data)
    ):
        return None
    return HybridHeader(
        header=data[:cursor],
        cert_der=cert_der,
        mlkem_public=mlkem_public,
        mlkem_ciphertext=mlkem_ciphertext,
        rsa_ciphertext=rsa_ciphertext,
        nonce=nonce,
        body_len=body_len,
        body=data[cursor:],
    )


def rsa_modulus_octets(recipient_pem: bytes) -> int:
    certificate = x509.load_pem_x509_certificate(recipient_pem)
    modulus = certificate.public_key().public_numbers().n
    return (modulus.bit_length() + 7) // 8


def _cek(ss_mlkem: bytes, ss_rsa: bytes, cert_der: bytes) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_KDF_SALT,
        info=_KDF_INFO + hashlib.sha256(cert_der).digest(),
    ).derive(ss_mlkem + ss_rsa)


def wrap_cms(cms: bytes, recipient_pem: bytes, recipient_der: bytes, mlkem_public: bytes) -> bytes:
    if not cms:
        raise _error("refusing to wrap an empty CMS payload")
    ss_mlkem, mlkem_ciphertext = MLKEM1024PublicKey.from_public_bytes(mlkem_public).encapsulate()
    ss_rsa = os.urandom(32)
    certificate = x509.load_pem_x509_certificate(recipient_pem)
    rsa_ciphertext = certificate.public_key().encrypt(
        ss_rsa,
        padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )
    nonce = os.urandom(NONCE_LEN)
    body_len = len(cms) + TAG_LEN
    header = _pack(recipient_der, mlkem_public, mlkem_ciphertext, rsa_ciphertext, body_len, nonce)
    body = AESGCM(_cek(ss_mlkem, ss_rsa, recipient_der)).encrypt(nonce, cms, header)
    if len(body) != body_len:
        raise _error("hybrid wrap length mismatch")
    return header + body


def _openssl_bin() -> str:
    override = os.environ.get("NMR_OPENSSL", "").strip()
    if override:
        path = Path(override)
        if not path.is_file() or not os.access(path, os.X_OK):
            raise _error("sealed dump failed to decrypt")
        return str(path)
    from nmr_backup.seal import openssl_path

    return openssl_path()


def _cms_decrypt(cms: bytes, rsa_key_pem: bytes) -> bytes:
    from nmr_backup.runtime_env import ensure_private_tmp, subprocess_env

    private = ensure_private_tmp()
    with tempfile.NamedTemporaryFile(dir=private, delete=True) as key_file:
        key_file.write(rsa_key_pem)
        key_file.flush()
        os.fchmod(key_file.fileno(), 0o600)
        done = subprocess.run(
            [_openssl_bin(), "cms", "-decrypt", "-binary", "-inform", "DER", "-inkey", key_file.name],
            input=cms,
            capture_output=True,
            env=subprocess_env(),
        )
    if done.returncode != 0:
        raise _error("sealed dump failed to decrypt")
    return done.stdout


def decrypt_dump(data: bytes, rsa_key_pem: bytes, mlkem_seed: bytes | None) -> bytes:
    parsed = parse_hybrid(data) if data.startswith(MAGIC) else None
    if data.startswith(MAGIC) and parsed is None:
        raise _error("sealed dump is not a single CMS value")
    if parsed is None:
        return _cms_decrypt(data, rsa_key_pem)
    if mlkem_seed is None or len(mlkem_seed) != SEED_LEN:
        raise _error("hybrid dump needs the offline ML-KEM-1024 seed")
    try:
        private = MLKEM1024PrivateKey.from_seed_bytes(mlkem_seed)
    except ValueError as exc:
        raise _error("hybrid dump needs the offline ML-KEM-1024 seed") from exc
    if not hmac.compare_digest(private.public_key().public_bytes_raw(), parsed.mlkem_public):
        raise _error("sealed dump is not addressed to the configured recipient")
    try:
        ss_mlkem = private.decapsulate(parsed.mlkem_ciphertext)
        rsa_private = serialization.load_pem_private_key(rsa_key_pem, password=None)
        ss_rsa = rsa_private.decrypt(
            parsed.rsa_ciphertext,
            padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
        )
        cms = AESGCM(_cek(ss_mlkem, ss_rsa, parsed.cert_der)).decrypt(parsed.nonce, parsed.body, parsed.header)
    except Exception as exc:
        raise _error("sealed dump failed to decrypt") from exc
    if len(ss_rsa) != 32:
        raise _error("sealed dump failed to decrypt")
    return _cms_decrypt(cms, rsa_key_pem)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 3:
        sys.stderr.write("usage: python -m nmr_backup.hybrid DUMP RSA_KEY MLKEM_SEED\n")
        return 2
    try:
        plain = decrypt_dump(Path(args[0]).read_bytes(), Path(args[1]).read_bytes(), Path(args[2]).read_bytes())
    except Exception as exc:
        sys.stderr.write(f"decrypt failed: {exc}\n")
        return 1
    sys.stdout.buffer.write(plain)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
