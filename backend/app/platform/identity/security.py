"""Hashing, token generation and input normalisation for identity."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from email_validator import EmailNotValidError, validate_email

_hasher = PasswordHasher()  # Argon2id with library-recommended parameters
# Verified against when the user does not exist, so timing does not reveal accounts.
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing-equalisation")

PHONE = re.compile(r"^\+[1-9]\d{7,14}$")  # E.164
PASSWORD_MIN, PASSWORD_MAX = 12, 128


class InvalidInput(ValueError):
    pass


def normalise_contact(channel: str, value: str) -> str:
    value = value.strip()
    if channel == "email":
        try:
            return validate_email(value, check_deliverability=False).normalized.lower()
        except EmailNotValidError as exc:
            raise InvalidInput("invalid email address") from exc
    if channel == "sms":
        compact = re.sub(r"[\s-]", "", value)
        if not PHONE.match(compact):
            raise InvalidInput("phone number must be in international format, e.g. +919812345678")
        return compact
    raise InvalidInput("channel must be 'email' or 'sms'")


def normalise_identifier(value: str) -> str:
    value = value.strip()
    if "@" in value:
        return value.lower()
    return re.sub(r"[\s-]", "", value)


def check_password_policy(password: str, identifiers: list[str]) -> None:
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise InvalidInput(f"password must be {PASSWORD_MIN}-{PASSWORD_MAX} characters")
    lowered = password.lower()
    for ident in identifiers:
        local = ident.split("@")[0].lower().lstrip("+")
        if len(local) >= 4 and local in lowered:
            raise InvalidInput("password must not contain your email or phone number")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def new_otp_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def otp_hash(secret_key: str, challenge_id: uuid.UUID, code: str) -> bytes:
    msg = f"{challenge_id}:{code}".encode()
    return hmac.new(secret_key.encode(), msg, hashlib.sha256).digest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
