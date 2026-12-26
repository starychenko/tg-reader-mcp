# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Sealed secrets: written with the public key (any container), read only with the private key (collector)."""
import base64
import binascii
import hashlib
import os
from pathlib import Path

from nacl.public import PrivateKey, PublicKey, SealedBox
from nacl.exceptions import CryptoError as _NaclError

from .lang import tr

NO_KEY, DAMAGED = tr("no key", "немає ключа"), tr("damaged", "пошкоджено")


class CryptoError(Exception):
    pass


def key_id(public_b64: str) -> str:
    return hashlib.sha256(base64.b64decode(public_b64)).hexdigest()[:8]


def generate_keypair(dir: Path) -> bool:
    """Create master.key (600) and master.pub (644) unless master.key exists. True if created."""
    dir = Path(dir)
    priv_path, pub_path = dir / "master.key", dir / "master.pub"
    if priv_path.exists():
        return False
    dir.mkdir(parents=True, exist_ok=True)
    sk = PrivateKey.generate()
    _write_key(priv_path, bytes(sk), 0o600)
    _write_key(pub_path, bytes(sk.public_key), 0o644)
    return True


def restore_public(dir: Path) -> bool:
    """master.pub computed from master.key when only that one came back from the offline copy. True if written.
    CryptoError: master.key cannot be read or is damaged."""
    priv_path, pub_path = Path(dir) / "master.key", Path(dir) / "master.pub"
    if pub_path.exists() or not priv_path.exists():
        return False
    _write_key(pub_path, bytes(PrivateKey(_read_key(priv_path)).public_key), 0o644)
    return True


def _write_key(path: Path, raw: bytes, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        f.write(base64.b64encode(raw).decode() + "\n")
    os.chmod(path, mode)


def _read_key(path: Path) -> bytes:
    try:
        text = Path(path).read_text().strip()
    except (OSError, UnicodeDecodeError):   # missing, unreadable for the app user, a directory, binary
        raise CryptoError(NO_KEY) from None
    try:
        raw = base64.b64decode(text, validate=True)
    except ValueError:   # not base64, or not even ASCII (the mark Notepad puts at the start)
        raise CryptoError(DAMAGED) from None
    if len(raw) != 32:
        raise CryptoError(DAMAGED)
    return raw


def key_works(private_path: Path) -> bool:
    """Whether there is a private key at all: tells a missing or broken key from a bad token."""
    try:
        PrivateKey(_read_key(private_path))
    except (CryptoError, ValueError):
        return False
    return True


def seal(plaintext: bytes, public_path: Path) -> str:
    pub = _read_key(public_path)
    try:
        box = SealedBox(PublicKey(pub))
    except ValueError:
        raise CryptoError(DAMAGED) from None
    kid = hashlib.sha256(pub).hexdigest()[:8]
    return f"v1:{kid}:{base64.b64encode(box.encrypt(plaintext)).decode()}"


def unseal(token: str, private_path: Path) -> bytes:
    try:
        sk = PrivateKey(_read_key(private_path))
    except ValueError:
        raise CryptoError(DAMAGED) from None
    parts = token.split(":", 2)
    if len(parts) != 3 or parts[0] != "v1":
        raise CryptoError(DAMAGED)
    if parts[1] != hashlib.sha256(bytes(sk.public_key)).hexdigest()[:8]:
        raise CryptoError(tr("another key", "ключ не той"))
    try:
        return SealedBox(sk).decrypt(base64.b64decode(parts[2], validate=True))
    except (_NaclError, binascii.Error, ValueError):
        raise CryptoError(DAMAGED) from None
