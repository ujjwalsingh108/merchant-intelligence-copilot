import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

password_hasher = PasswordHasher()
DUMMY_PASSWORD_HASH = password_hasher.hash("not-a-real-password-for-timing-safety")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_password(password: str) -> bool:
    return bool(password and not password.isspace()) and 12 <= len(password) <= 128


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except (VerificationError, ValueError):
        return False


def verify_password_or_dummy(password: str, password_hash: str | None) -> bool:
    if password_hash is not None:
        return verify_password(password, password_hash)
    return verify_password(password, DUMMY_PASSWORD_HASH)


def needs_password_rehash(password_hash: str) -> bool:
    return password_hasher.check_needs_rehash(password_hash)


def random_secret(length: int = 48) -> str:
    return secrets.token_urlsafe(length)


def sha256_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_access_token(
    *,
    secret: str,
    issuer: str,
    audience: str,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    family_id: uuid.UUID,
    ttl_minutes: int,
) -> tuple[str, int]:
    now = datetime.now(UTC)
    expires = now + timedelta(minutes=ttl_minutes)
    payload = {
        "sub": str(user_id),
        "sid": str(session_id),
        "fam": str(family_id),
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
        "iss": issuer,
        "aud": audience,
        "type": "access",
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, secret, algorithm="HS256"), ttl_minutes * 60


def decode_access_token(token: str, *, secret: str, issuer: str, audience: str) -> dict:
    return jwt.decode(
        token,
        secret,
        algorithms=["HS256"],
        issuer=issuer,
        audience=audience,
        options={"require": ["sub", "sid", "fam", "iat", "exp", "iss", "aud", "type", "jti"]},
    )


def constant_time_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left, right)
