import pytest
from cryptography.fernet import Fernet

from shared.encryption import DecryptionError, decrypt, encrypt


def test_round_trip_and_ciphertext_hides_the_value():
    key = Fernet.generate_key().decode()
    token = encrypt("-----BEGIN PRIVATE KEY-----", key)
    assert "PRIVATE" not in token
    assert decrypt(token, key) == "-----BEGIN PRIVATE KEY-----"


def test_another_key_raises_instead_of_returning_garbage():
    token = encrypt("secret", Fernet.generate_key().decode())
    with pytest.raises(DecryptionError):
        decrypt(token, Fernet.generate_key().decode())
