import asyncio
import hashlib
import hmac
import json
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from cryptography.fernet import Fernet

from .config import get_settings

_ph = PasswordHasher()  # Argon2id, library defaults (RFC 9106 low-memory profile)
_DUMMY = _ph.hash("not-a-real-password")


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_ph.hash, password)


async def check_password(stored: str | None, password: str) -> bool:
    """Always does one hash verification so unknown users take as long as known ones."""
    def run():
        try:
            _ph.verify(stored or _DUMMY, password)
            return stored is not None
        except (Argon2Error, InvalidHashError):
            return False
    return await asyncio.to_thread(run)


def token(n: int = 32) -> str:
    return secrets.token_urlsafe(n)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def sign(value: str) -> str:
    key = get_settings().secret_key or "dev-only-key"
    return hmac.new(key.encode(), value.encode(), hashlib.sha256).hexdigest()


def _fernet() -> Fernet:
    return Fernet(get_settings().encryption_key.encode())


def encrypt(data) -> str:
    return _fernet().encrypt(json.dumps(data).encode()).decode()


def decrypt(blob: str | None, default=None):
    return default if not blob else json.loads(_fernet().decrypt(blob.encode()))
