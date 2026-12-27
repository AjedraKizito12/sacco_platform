"""Tests for the argon2id password hashing wrapper.

These tests intentionally use the real argon2id implementation (not mocked)
because the point of the module is correct password hashing. Each hash call
takes ~200–400 ms due to the OWASP-recommended parameters. This is expected
and acceptable — the test suite has ~6 tests here, adding ~2 s total.
"""
import pytest

from app.modules.iam.passwords.service import hash_password, needs_rehash, verify_password


def test_hash_is_not_plaintext():
    hashed = hash_password("CorrectHorseBatteryStaple!")
    assert hashed != "CorrectHorseBatteryStaple!"
    assert "CorrectHorseBatteryStaple" not in hashed


def test_hash_uses_argon2id_scheme():
    hashed = hash_password("CorrectHorseBatteryStaple!")
    # argon2id hashes are self-describing PHC strings: $argon2id$v=19$...
    assert hashed.startswith("$argon2id$"), f"Unexpected prefix: {hashed[:30]}"


def test_hash_is_non_deterministic():
    # Two hashes of the same password must differ (random salt per call).
    h1 = hash_password("CorrectHorseBatteryStaple!")
    h2 = hash_password("CorrectHorseBatteryStaple!")
    assert h1 != h2


def test_verify_correct_password_returns_true():
    hashed = hash_password("CorrectHorseBatteryStaple!")
    assert verify_password("CorrectHorseBatteryStaple!", hashed) is True


def test_verify_wrong_password_returns_false():
    hashed = hash_password("CorrectHorseBatteryStaple!")
    assert verify_password("WrongPassword123!", hashed) is False


def test_hash_password_rejects_too_short_password():
    # Default minimum is 12 characters; "tooshort" has 8.
    with pytest.raises(ValueError, match="at least 12"):
        hash_password("tooshort")


def test_hash_password_accepts_exactly_minimum_length():
    # 12 characters — exactly at the boundary; must not raise.
    hashed = hash_password("A" * 12)
    assert verify_password("A" * 12, hashed) is True


def test_needs_rehash_returns_false_for_current_parameters():
    hashed = hash_password("CorrectHorseBatteryStaple!")
    # Hash was just produced with the current context — no rehash needed.
    assert needs_rehash(hashed) is False


def test_needs_rehash_returns_true_for_outdated_bcrypt_hash():
    # A legacy bcrypt hash from before the argon2id migration still verifies,
    # but needs a rehash.
    import bcrypt

    legacy_hash = bcrypt.hashpw(b"CorrectHorseBatteryStaple!", bcrypt.gensalt(rounds=4)).decode()
    assert verify_password("CorrectHorseBatteryStaple!", legacy_hash) is True
    assert needs_rehash(legacy_hash) is True


# ── Compatibility with hashes already stored in the database ────────────────
# These literals were produced by the previous passlib-based implementation
# (passlib 1.7.4 CryptContext, 2026-12-27). Stored hashes must keep
# verifying, and keep the same rehash decision, after any change of library.

_PW = "CorrectHorseBatteryStaple!"
_PASSLIB_CURRENT = (
    "$argon2id$v=19$m=65536,t=3,p=4$WQvhPGdszXkPQYhxznlP6Q$Or1sqhPxEm6q9eOJGQYY5Vsd2g/7kpslVQyEyDX7V8M"
)
_PASSLIB_OLD_PARAMS = (
    "$argon2id$v=19$m=32768,t=2,p=2$c+6dEwIAIOS8d64Vwtj7Xw$L5fnPHU3P+z5MoenhSSRAX7K8yJsZ1N/hpRTVENk9S8"
)
_PASSLIB_ARGON2I = (
    "$argon2i$v=19$m=65536,t=3,p=4$RIjR+h+jFMKYU0qp1boXIg$f5D+FXGQCrVkf4o/smKvdfvh16Pxkr/sCxM0oiPmkzw"
)
_PASSLIB_BCRYPT = "$2b$04$3BKam5kAPHOsvkilF.u7qOli4Z8bnOuqK.Sav5cgQ9pMEvIhxd7SG"


@pytest.mark.parametrize(
    ("stored", "rehash"),
    [
        (_PASSLIB_CURRENT, False),
        (_PASSLIB_OLD_PARAMS, True),
        (_PASSLIB_ARGON2I, True),
        (_PASSLIB_BCRYPT, True),
    ],
    ids=["argon2id-current", "argon2id-old-params", "argon2i", "bcrypt"],
)
def test_previously_stored_hashes(stored: str, rehash: bool):
    assert verify_password(_PW, stored) is True
    assert verify_password("WrongPassword123!", stored) is False
    assert needs_rehash(stored) is rehash


@pytest.mark.parametrize(
    "garbage", ["", "plaintext", "$argon2id$garbage", "$2b$04$short", "$argon2id$v=19$m=1"]
)
def test_verify_never_raises_on_malformed_hashes(garbage: str):
    assert verify_password(_PW, garbage) is False


def test_new_hashes_use_current_parameters():
    assert hash_password(_PW).startswith("$argon2id$v=19$m=65536,t=3,p=4$")
