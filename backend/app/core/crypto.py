"""Field-level encryption for sensitive values stored in the database (bank account
numbers, ADR-0004: "encrypted at rest, access-restricted, audited").

AES-256-GCM with a random 96-bit nonce per value. Each ciphertext records the id of the key
that made it, so keys can be rotated: the first key in GOXL_DATA_ENCRYPTION_KEYS encrypts,
every listed key can decrypt. The associated data binds a ciphertext to its row (e.g.
organisation and record id), so a value copied into another row does not decrypt.

Keys live in configuration (a secrets manager in deployment), never in the database, so a
database dump alone does not reveal the values. The production start-up guard refuses the
development key (app.core.config.validate_for_environment).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
from dataclasses import dataclass
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings

NONCE = 12
_FORMAT = 1


class CryptoError(ValueError):
    pass


def parse_keys(spec: str) -> list[tuple[str, bytes]]:
    """'kid:base64key[,kid:base64key...]' -> [(kid, 32-byte key)], current key first."""
    keys: list[tuple[str, bytes]] = []
    for part in (p.strip() for p in spec.split(",")):
        if not part:
            continue
        kid, sep, b64 = part.partition(":")
        if not sep or not kid or len(kid) > 32 or not kid.isascii():
            raise CryptoError("each key must be written as <id>:<base64 of 32 bytes>")
        try:
            key = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4))
        except (binascii.Error, ValueError) as exc:
            raise CryptoError(f"key {kid!r} is not valid base64") from exc
        if len(key) != 32:
            raise CryptoError(f"key {kid!r} must be 32 bytes (AES-256)")
        if any(k == kid for k, _ in keys):
            raise CryptoError(f"duplicate key id {kid!r}")
        keys.append((kid, key))
    if not keys:
        raise CryptoError("no encryption key configured")
    return keys


@dataclass(frozen=True)
class FieldCipher:
    keys: tuple[tuple[str, bytes], ...]

    def encrypt(self, plaintext: str, aad: bytes) -> bytes:
        kid, key = self.keys[0]
        nonce = os.urandom(NONCE)
        sealed = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), aad)
        k = kid.encode("ascii")
        return bytes([_FORMAT, len(k)]) + k + nonce + sealed

    def decrypt(self, blob: bytes, aad: bytes) -> str:
        if len(blob) < 2 or blob[0] != _FORMAT:
            raise CryptoError("unknown ciphertext format")
        n = blob[1]
        kid = blob[2 : 2 + n].decode("ascii", "replace")
        nonce = blob[2 + n : 2 + n + NONCE]
        sealed = blob[2 + n + NONCE :]
        key = dict(self.keys).get(kid)
        if key is None:
            raise CryptoError(f"encryption key {kid!r} is not configured")
        try:
            return AESGCM(key).decrypt(nonce, sealed, aad).decode("utf-8")
        except InvalidTag as exc:
            raise CryptoError("value cannot be decrypted (wrong key or tampered)") from exc

    def fingerprint(self, value: str, purpose: str) -> bytes:
        """Keyed hash for equality checks (e.g. the same bank account used by two vendors)
        without decrypting. Uses the current key, so it changes when the key is rotated."""
        _, key = self.keys[0]
        derived = hmac.new(key, f"fingerprint:{purpose}".encode(), hashlib.sha256).digest()
        return hmac.new(derived, value.encode("utf-8"), hashlib.sha256).digest()


@lru_cache
def field_cipher() -> FieldCipher:
    return FieldCipher(tuple(parse_keys(get_settings().data_encryption_keys)))
