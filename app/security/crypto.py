from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


def _fernet_from_key(key: str) -> Fernet:
    if not key:
        raise ValueError("LLM token encryption key is not configured")
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(secret: str, key: str) -> str:
    return _fernet_from_key(key).encrypt(secret.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str, key: str) -> str:
    try:
        return _fernet_from_key(key).decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as e:
        raise ValueError("encrypted secret cannot be decrypted") from e
