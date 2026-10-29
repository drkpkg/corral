"""
Secrets at rest in corral's database (the cluster's client key, later stack secrets, ADR 0004).

Fernet (AES-128-CBC with HMAC-SHA256) under CORRAL_ENCRYPTION_KEY, which is separate from the
session key. A value that fails to decrypt raises: it is never returned as empty or as the
ciphertext.
"""

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app


class DecryptionError(Exception):
    """The value was not encrypted with this installation's key, or it was altered."""


def _fernet(key: str | None = None) -> Fernet:
    if key is None:
        key = current_app.extensions["corral_settings"].encryption_key
    return Fernet(key.encode())


def encrypt(plaintext: str, key: str | None = None) -> str:
    return _fernet(key).encrypt(plaintext.encode()).decode()


def decrypt(token: str, key: str | None = None) -> str:
    try:
        return _fernet(key).decrypt(token.encode()).decode()
    except InvalidToken:
        raise DecryptionError("the value does not decrypt with CORRAL_ENCRYPTION_KEY") from None
