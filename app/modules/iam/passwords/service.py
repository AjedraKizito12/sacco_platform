"""argon2id password hashing (argon2-cffi), with legacy bcrypt verification.

A single module-level ``PasswordHasher`` is configured at OWASP-recommended
server-side parameters and reused across all calls. Legacy bcrypt hashes
(``$2a$``/``$2b$``/``$2y$``) still verify via the ``bcrypt`` package, and
``needs_rehash`` always returns ``True`` for them, triggering a transparent
upgrade on next successful login.

Hashes are standard PHC strings (``$argon2id$v=19$m=...,t=...,p=...$salt$hash``),
the same format the previous passlib-based implementation produced, so
hashes already in the database keep working (pinned by
``tests/modules/iam/passwords/test_password_service.py``).

OWASP argon2id recommendations (server-side, 2023):
    memory_cost  = 64 MB (65536 KiB)
    time_cost    = 3 iterations
    parallelism  = 4 threads

Do not change these defaults without re-reviewing the OWASP guidance and
updating the ``@validator`` in Settings if the minimum-length rule changes.
"""
from __future__ import annotations

import functools
import secrets

import bcrypt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from argon2.low_level import Type

from app.core.config import get_settings

_hasher = PasswordHasher(
    # argon2id parameters — OWASP server-side recommendations.
    memory_cost=65536,  # 64 MB in KiB
    time_cost=3,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

_ARGON2_PREFIX = "$argon2"
_BCRYPT_PREFIXES = ("$2a$", "$2b$", "$2y$")


def hash_password(plain: str) -> str:
    """Hash *plain* using argon2id and return the PHC-formatted hash string.

    Validates minimum password length before hashing. Raises ``ValueError``
    if the password is shorter than ``settings.auth_password_min_length``.

    The returned string is safe to store directly in the ``hashed_password``
    column — it includes the algorithm, version, parameters, salt, and hash
    in a self-describing format (``$argon2id$v=19$...``).
    """
    min_length = get_settings().auth_password_min_length
    if len(plain) < min_length:
        raise ValueError(
            f"Password must be at least {min_length} characters"
        )
    return _hasher.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Return ``True`` if *plain* matches *hashed*, ``False`` otherwise.

    Both backends compare in constant time. Accepts argon2 (id/i) and legacy
    bcrypt hashes. Returns ``False`` — never raises — for any verification
    failure, including malformed or unrecognised hashes.
    """
    try:
        if hashed.startswith(_ARGON2_PREFIX):
            return _hasher.verify(hashed, plain)
        if hashed.startswith(_BCRYPT_PREFIXES):
            return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (VerificationError, InvalidHashError, ValueError):
        return False
    return False


@functools.cache
def _nobodys_hash() -> str:
    return _hasher.hash(secrets.token_urlsafe(32))


def check_password(plain: str, hashed: str | None) -> bool:
    """``verify_password`` for a sign-in, where there may be no account or no password.

    It then does the same work against a hash nobody has, so the time a sign-in takes
    doesn't show whether the account exists.
    """
    if not hashed:
        verify_password(plain, _nobodys_hash())
        return False
    return verify_password(plain, hashed)


def needs_rehash(hashed: str) -> bool:
    """Return ``True`` if *hashed* was produced with outdated parameters.

    Call this after a successful ``verify_password`` and, if ``True``,
    immediately hash the plaintext again with ``hash_password`` and persist
    the new hash. This provides transparent parameter upgrades without
    requiring users to change their passwords.

    Returns ``True`` for:
    - Hashes produced with an older argon2id parameter set (e.g., lower
      memory_cost before a future parameter upgrade).
    - Hashes of a different argon2 variant (e.g., argon2i).
    - Any legacy bcrypt hash.

    Raises ``ValueError`` for an unrecognised or malformed argon2 hash. Callers
    only call this after ``verify_password`` succeeded, so that can't happen
    on the login path.
    """
    if hashed.startswith(_BCRYPT_PREFIXES):
        return True
    if hashed.startswith(_ARGON2_PREFIX):
        return _hasher.check_needs_rehash(hashed)
    raise ValueError("Unrecognised password hash format")
