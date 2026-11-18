"""cairn.secrets: Fernet encryption of per-user tokens with a key from CAIRN_SECRET_KEY."""

from __future__ import annotations

import pytest

from cairn.secrets import SecretError, decrypt, encrypt, last4


def test_round_trip_uses_settings_key(settings) -> None:
    token = "ghp_exampleTokenValue1234"
    ct = encrypt(token)
    assert token not in ct and ct.isascii()
    assert decrypt(ct) == token
    assert encrypt(token) != ct  # random IV: same input, different ciphertext


def test_other_key_cannot_decrypt() -> None:
    ct = encrypt("secret-value", secret_key="key-one")
    assert decrypt(ct, secret_key="key-one") == "secret-value"
    with pytest.raises(SecretError):
        decrypt(ct, secret_key="key-two")
    with pytest.raises(SecretError):
        decrypt("not a token", secret_key="key-one")


def test_unicode_and_last4() -> None:
    assert decrypt(encrypt("pässwörd-✓", secret_key="k"), secret_key="k") == "pässwörd-✓"
    assert last4("abcdefgh1234") == "1234"
    assert last4("short") == ""
