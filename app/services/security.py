"""Password hashing, and secret tokens stored only as hashes."""

import hashlib
import secrets

import anyio
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()  # Argon2id with the library's recommended settings
_decoy_hash = _hasher.hash(secrets.token_urlsafe(16))
# Hashing is slow on purpose. At most 4 at once, on side threads, so other requests keep moving.
_hash_slots = anyio.CapacityLimiter(4)


async def hash_password(password: str) -> str:
    return await anyio.to_thread.run_sync(_hasher.hash, password, limiter=_hash_slots)


async def password_matches(password: str, stored_hash: str | None) -> bool:
    """With no stored hash we still do the work, so timing does not reveal which emails exist."""

    def check() -> bool:
        try:
            return _hasher.verify(stored_hash or _decoy_hash, password)
        except (VerificationError, InvalidHashError):
            return False

    matches = await anyio.to_thread.run_sync(check, limiter=_hash_slots)
    return matches and stored_hash is not None


def new_secret() -> str:
    return "twg_" + secrets.token_urlsafe(32)


def hash_secret(secret: str) -> str:
    """SHA-256 is right here because the secret is long and random, unlike a password."""
    return hashlib.sha256(secret.encode()).hexdigest()
