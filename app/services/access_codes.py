"""Secure generation, hashing and verification of WordQuest access codes.

Plaintext codes are returned only when created or refreshed. The database
stores keyed HMAC-SHA256 digests, never the original six-digit values.

Online guessing is limited to five failed attempts per device in a
15-minute window, followed by a 15-minute lockout.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.player import AccessCode, AccessCodeAttempt


CODE_LENGTH = 6
CODE_SPACE = 10 ** CODE_LENGTH

MAX_FAILED_ATTEMPTS = 5
ATTEMPT_WINDOW_MINUTES = 15
LOCKOUT_MINUTES = 15


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime | None:
    """Normalize database timestamps, including SQLite-naive values, to UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _get_pepper() -> bytes:
    """Load the private HMAC secret and reject weak/missing configuration."""
    pepper = settings.access_code_pepper
    if not pepper or len(pepper) < 32:
        raise RuntimeError(
            "ACCESS_CODE_PEPPER must contain at least 32 characters."
        )
    return pepper.encode("utf-8")


def generate_access_code() -> str:
    """Generate a cryptographically random six-digit code."""
    return f"{secrets.randbelow(CODE_SPACE):0{CODE_LENGTH}d}"


def hash_access_code(code: str) -> str:
    """Return the keyed digest of a valid six-digit code."""
    if not verify_access_code_format(code):
        raise ValueError("Access codes must contain exactly six digits.")

    return hmac.new(
        _get_pepper(),
        code.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_access_code_format(code: str) -> bool:
    """Check code shape without checking whether the code exists."""
    return (
        isinstance(code, str)
        and len(code) == CODE_LENGTH
        and code.isascii()
        and code.isdigit()
    )


def make_attempt_key(device_id: str) -> str:
    """Create a non-reversible rate-limit key for a device.

    This intentionally does not trust forwarded IP headers. A device
    credential is already high entropy and is stable across requests.
    """
    message = f"access-attempt:{device_id}".encode("utf-8")
    return hmac.new(_get_pepper(), message, hashlib.sha256).hexdigest()


def make_player_attempt_key(player_id: str) -> str:
    """Create a separate non-reversible rate-limit key for an account.

    Voucher redemption uses account authentication rather than device
    authentication. A separate namespace prevents failed voucher guesses
    from affecting the existing device activation attempt counter.
    """
    message = f"access-attempt:player:{player_id}".encode("utf-8")
    return hmac.new(_get_pepper(), message, hashlib.sha256).hexdigest()


def get_player_attempt_record(
    db: Session,
    player_id: str,
) -> AccessCodeAttempt:
    """Retrieve or create the account's persistent voucher attempt bucket.

    The caller must lock the corresponding PlayerAccount row first. This
    serializes first-time bucket creation for concurrent requests belonging
    to the same account.
    """
    key = make_player_attempt_key(player_id)
    record = db.scalar(
        select(AccessCodeAttempt)
        .where(AccessCodeAttempt.attempt_key == key)
        .with_for_update()
    )

    if record is None:
        now = utc_now()
        record = AccessCodeAttempt(
            attempt_key=key,
            failed_attempts=0,
            window_started_at=now,
            last_attempt_at=now,
        )
        db.add(record)
        db.flush()

    return record


def get_attempt_record(
    db: Session,
    device_id: str,
) -> AccessCodeAttempt:
    """Retrieve or create the device's persistent attempt bucket.

    The caller must lock the PlayerDevice row first. That serializes
    first-time bucket creation for requests from the same device.
    """
    key = make_attempt_key(device_id)
    record = db.scalar(
        select(AccessCodeAttempt)
        .where(AccessCodeAttempt.attempt_key == key)
        .with_for_update()
    )

    if record is None:
        now = utc_now()
        record = AccessCodeAttempt(
            attempt_key=key,
            failed_attempts=0,
            window_started_at=now,
            last_attempt_at=now,
        )
        db.add(record)
        db.flush()

    return record


def is_attempt_locked(record: AccessCodeAttempt) -> bool:
    """Return whether the attempt bucket is currently locked."""
    locked_until = as_utc(record.locked_until)
    return locked_until is not None and locked_until > utc_now()


def record_failed_attempt(record: AccessCodeAttempt) -> None:
    """Increment failures and apply the configured temporary lockout."""
    now = utc_now()
    window_started = as_utc(record.window_started_at)

    if (
        window_started is None
        or now - window_started > timedelta(minutes=ATTEMPT_WINDOW_MINUTES)
    ):
        record.window_started_at = now
        record.failed_attempts = 0

    record.failed_attempts += 1
    record.last_attempt_at = now

    if record.failed_attempts >= MAX_FAILED_ATTEMPTS:
        record.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)


def reset_attempts(record: AccessCodeAttempt) -> None:
    """Reset failed attempts after successful code verification."""
    now = utc_now()
    record.failed_attempts = 0
    record.window_started_at = now
    record.last_attempt_at = now
    record.locked_until = None


def get_access_code_by_value(
    db: Session,
    code: str,
    *,
    lock: bool = False,
) -> AccessCode | None:
    """Find a code by its HMAC digest, optionally locking its database row."""
    if not verify_access_code_format(code):
        return None

    query = select(AccessCode).where(
        AccessCode.code_hash == hash_access_code(code)
    )

    if lock:
        query = query.with_for_update()

    return db.scalar(query)


def code_is_usable(code: AccessCode) -> bool:
    """Check active status and expiry; balance is checked by the caller."""
    if not code.is_active or code.revoked_at is not None:
        return False

    expiry = as_utc(code.expires_at)
    return expiry is None or expiry > utc_now()
