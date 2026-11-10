import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings


def _key(version: int) -> bytes:
    value = getattr(get_settings(), f"secret_encryption_key_v{version}", None)
    if not value:
        raise RuntimeError(f"SECRET_ENCRYPTION_KEY_V{version} is required")
    key = base64.b64decode(value, validate=True)
    if len(key) != 32:
        raise RuntimeError("Encryption key must be 32 bytes")
    return key


def encrypt_secret(secret: str, version: int = 1) -> str:
    nonce = os.urandom(12)
    ciphertext = AESGCM(_key(version)).encrypt(nonce, secret.encode(), None)
    return base64.b64encode(nonce + ciphertext).decode()


def decrypt_secret(encrypted_secret: str, version: int = 1) -> str:
    raw = base64.b64decode(encrypted_secret, validate=True)
    return AESGCM(_key(version)).decrypt(raw[:12], raw[12:], None).decode()
