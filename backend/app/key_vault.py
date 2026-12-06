"""Encrypt user-supplied provider keys at rest using the stable app secret."""
import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken


def _fernet() -> Fernet:
    secret = os.getenv("SECRET_KEY", "local-development-secret-change-before-deployment")
    if len(secret)<32 or len(set(secret))<12 or any(marker in secret.lower() for marker in ("replace-with","change-me","placeholder","example-secret")):
        raise RuntimeError("Set a unique SECRET_KEY of at least 32 characters before saving personal provider keys")
    master = secret.encode("utf-8")
    derived = hashlib.sha256(b"ppt-ai:user-gemini-key:v1\0" + master).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_gemini_key(api_key: str) -> str:
    clean = api_key.strip()
    if not clean or any(char.isspace() for char in clean):
        raise ValueError("Enter a valid Gemini API key without spaces")
    return _fernet().encrypt(clean.encode("utf-8")).decode("ascii")


def decrypt_gemini_key(encrypted: str) -> str:
    try:
        return _fernet().decrypt(encrypted.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError, ValueError) as exc:
        raise RuntimeError("Saved Gemini key could not be decrypted. Remove it and save the key again.") from exc


def gemini_key_summary(encrypted: str | None) -> dict[str, str | bool | None]:
    if not encrypted:
        return {"configured": False, "last4": None}
    key = decrypt_gemini_key(encrypted)
    return {"configured": True, "last4": key[-4:]}
