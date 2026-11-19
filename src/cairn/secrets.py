"""Encrypt small per-user secrets (GitHub and W&B tokens) before they are stored.

Fernet (AES-128-CBC + HMAC-SHA256) with a key derived from CAIRN_SECRET_KEY by HKDF-SHA256.

Changing the key: set the new CAIRN_SECRET_KEY and put the old one in CAIRN_SECRET_KEY_PREVIOUS.
decrypt() then reads secrets made with either key (MultiFernet); encrypt() always uses the new
one. Run `python -m cairn.manage rotate-secrets` to re-encrypt every stored secret with the new
key, then remove CAIRN_SECRET_KEY_PREVIOUS. Without the old key, old secrets cannot be read any
more: decrypt() raises SecretError and the user has to enter the token again.

    from cairn.secrets import encrypt, decrypt, last4
    row.ciphertext = encrypt(token)
    token = decrypt(row.ciphertext)

Never log, return or print a decrypted secret. APIs show only `last4(token)` and metadata.
"""

from __future__ import annotations

import base64
import re
from functools import lru_cache
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from cairn.config import get_settings

# Things that must never go into git (and maybe to a remote), nor into the event log: tokens
# and private keys. Used by the git secret scan (vault/gitops.py) and `scrub` (events.py).
SECRET_PATTERNS = [
    re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{32,}\b"),
    re.compile(r"\bcairn_[A-Za-z0-9_-]{24,}\b"),
    re.compile(r"(?im)^\s*CAIRN_SECRET_KEY\s*=\s*\S+"),
]
SECRET_MARK = "[removed: looks like a secret]"


def scrub(value: Any) -> Any:
    """`value` (text, or lists and maps of text) with token-like strings replaced."""
    if isinstance(value, str):
        out = value
        for pat in SECRET_PATTERNS:
            out = pat.sub(SECRET_MARK, out)
        return out
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


_SALT = b"cairn-user-secrets-v1"
_INFO = b"cairn fernet key for user secrets"


class SecretError(ValueError):
    """The secret cannot be decrypted (wrong key, CAIRN_SECRET_KEY changed, or damaged data)."""


@lru_cache(maxsize=8)
def _fernet(secret_key: str) -> Fernet:
    if not secret_key:
        raise SecretError("CAIRN_SECRET_KEY is empty")
    raw = HKDF(algorithm=hashes.SHA256(), length=32, salt=_SALT, info=_INFO).derive(
        secret_key.encode("utf-8")
    )
    return Fernet(base64.urlsafe_b64encode(raw))


def encrypt(plaintext: str, *, secret_key: str | None = None) -> str:
    """Encrypt a string. Returns URL-safe ASCII text (safe to store in a Text column)."""
    key = secret_key if secret_key is not None else get_settings().secret_key
    return _fernet(key).encrypt(plaintext.encode("utf-8")).decode("ascii")


def _reader(secret_key: str | None) -> Fernet | MultiFernet:
    """The key(s) decrypt() tries: the given key, or the current key then the previous one."""
    if secret_key is not None:
        return _fernet(secret_key)
    settings = get_settings()
    previous = (settings.secret_key_previous or "").strip()
    if previous and previous != settings.secret_key:
        return MultiFernet([_fernet(settings.secret_key), _fernet(previous)])
    return _fernet(settings.secret_key)


def decrypt(ciphertext: str, *, secret_key: str | None = None) -> str:
    """Decrypt what encrypt() returned (also with CAIRN_SECRET_KEY_PREVIOUS). Raises SecretError
    when it cannot."""
    try:
        return _reader(secret_key).decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeError) as e:
        raise SecretError("This secret cannot be read. Please enter it again.") from e


def rotate(ciphertext: str) -> str:
    """The same secret encrypted with the current key (reads it with the current or the previous
    key). Raises SecretError when neither key can read it."""
    return encrypt(decrypt(ciphertext))


def rotate_all(db: Any) -> tuple[int, int]:
    """Re-encrypt every stored user secret with the current key. Returns (rotated, unreadable).
    Unreadable secrets are left as they are (the user enters them again). No commit."""
    from sqlalchemy import select

    from cairn.models.github import UserSecret

    done = bad = 0
    for row in db.scalars(select(UserSecret)):
        if not row.ciphertext:
            continue
        try:
            row.ciphertext = rotate(row.ciphertext)
            done += 1
        except SecretError:
            bad += 1
    return done, bad


def last4(secret: str) -> str:
    """The last 4 characters, for display ("…abcd"). Empty for short secrets."""
    return secret[-4:] if len(secret) >= 8 else ""
