"""Unit tests for WordQuest access-code security and validation."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.services import access_codes


@pytest.fixture
def access_code_pepper(monkeypatch):
    """Provide a test-only HMAC secret without exposing production secrets."""
    monkeypatch.setattr(
        settings,
        "access_code_pepper",
        "test-only-access-code-pepper-0123456789abcdef",
    )


def test_generate_access_code_has_six_ascii_digits():
    """Generated codes must always contain exactly six digits."""
    for _ in range(100):
        code = access_codes.generate_access_code()

        assert len(code) == 6
        assert code.isascii()
        assert code.isdigit()


@pytest.mark.parametrize(
    "code",
    [
        "000000",
        "123456",
        "999999",
    ],
)
def test_valid_access_code_format(code):
    assert access_codes.verify_access_code_format(code)


@pytest.mark.parametrize(
    "code",
    [
        "",
        "12345",
        "1234567",
        "12a456",
        "１２３４５６",
        "123 56",
        None,
        123456,
    ],
)
def test_invalid_access_code_format(code):
    assert not access_codes.verify_access_code_format(code)


def test_hash_access_code_is_deterministic(access_code_pepper):
    """The same code and pepper must produce the same digest."""
    first = access_codes.hash_access_code("123456")
    second = access_codes.hash_access_code("123456")

    assert first == second
    assert len(first) == 64


def test_hash_access_code_does_not_return_plaintext(access_code_pepper):
    digest = access_codes.hash_access_code("123456")

    assert digest != "123456"
    assert "123456" not in digest


def test_hash_access_code_rejects_invalid_code(access_code_pepper):
    with pytest.raises(ValueError):
        access_codes.hash_access_code("12345")


def test_hash_access_code_requires_configured_pepper(monkeypatch):
    """Missing or weak secrets must prevent code hashing."""
    monkeypatch.setattr(settings, "access_code_pepper", "too-short")

    with pytest.raises(RuntimeError):
        access_codes.hash_access_code("123456")


def test_attempt_key_is_stable_and_device_specific(access_code_pepper):
    first = access_codes.make_attempt_key("device-one")
    second = access_codes.make_attempt_key("device-one")
    third = access_codes.make_attempt_key("device-two")

    assert first == second
    assert first != third
    assert len(first) == 64
    assert "device-one" not in first


def test_player_attempt_key_is_stable_and_account_specific(access_code_pepper):
    """The same account gets a stable key, distinct from other accounts."""
    first = access_codes.make_player_attempt_key("player-one")
    second = access_codes.make_player_attempt_key("player-one")
    third = access_codes.make_player_attempt_key("player-two")

    assert first == second
    assert first != third
    assert len(first) == 64
    assert "player-one" not in first


def test_player_attempt_key_is_separate_from_device_namespace(access_code_pepper):
    """Account voucher attempts must not share a device activation bucket."""
    player_key = access_codes.make_player_attempt_key("same-id")
    device_key = access_codes.make_attempt_key("same-id")

    assert player_key != device_key
    assert len(player_key) == 64
    assert len(device_key) == 64


def test_five_failed_attempts_trigger_lockout(monkeypatch):
    """The fifth failure must activate the 15-minute lockout."""
    now = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(access_codes, "utc_now", lambda: now)

    record = SimpleNamespace(
        failed_attempts=0,
        window_started_at=now,
        last_attempt_at=now,
        locked_until=None,
    )

    for attempt in range(1, 6):
        access_codes.record_failed_attempt(record)
        assert record.failed_attempts == attempt

    assert record.locked_until == now + timedelta(minutes=15)
    assert access_codes.is_attempt_locked(record)


def test_attempt_lock_expires(monkeypatch):
    now = datetime(2026, 12, 22, 10, 20, tzinfo=timezone.utc)
    monkeypatch.setattr(access_codes, "utc_now", lambda: now)

    record = SimpleNamespace(
        locked_until=now - timedelta(seconds=1),
    )

    assert not access_codes.is_attempt_locked(record)


def test_failed_attempt_window_resets_after_15_minutes(monkeypatch):
    now = datetime(2026, 12, 22, 10, 20, tzinfo=timezone.utc)
    old_time = now - timedelta(minutes=16)

    monkeypatch.setattr(access_codes, "utc_now", lambda: now)

    record = SimpleNamespace(
        failed_attempts=4,
        window_started_at=old_time,
        last_attempt_at=old_time,
        locked_until=None,
    )

    access_codes.record_failed_attempt(record)

    assert record.failed_attempts == 1
    assert record.window_started_at == now
    assert record.last_attempt_at == now


def test_reset_attempts_clears_lockout(monkeypatch):
    now = datetime(2026, 12, 22, 10, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(access_codes, "utc_now", lambda: now)

    record = SimpleNamespace(
        failed_attempts=5,
        window_started_at=now - timedelta(minutes=5),
        last_attempt_at=now - timedelta(minutes=1),
        locked_until=now + timedelta(minutes=10),
    )

    access_codes.reset_attempts(record)

    assert record.failed_attempts == 0
    assert record.window_started_at == now
    assert record.last_attempt_at == now
    assert record.locked_until is None


def test_active_access_code_without_expiry_is_usable():
    code = SimpleNamespace(
        is_active=True,
        revoked_at=None,
        expires_at=None,
    )

    assert access_codes.code_is_usable(code)


def test_inactive_access_code_is_not_usable():
    code = SimpleNamespace(
        is_active=False,
        revoked_at=None,
        expires_at=None,
    )

    assert not access_codes.code_is_usable(code)


def test_revoked_access_code_is_not_usable():
    code = SimpleNamespace(
        is_active=True,
        revoked_at=datetime.now(timezone.utc),
        expires_at=None,
    )

    assert not access_codes.code_is_usable(code)


def test_expired_access_code_is_not_usable():
    code = SimpleNamespace(
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )

    assert not access_codes.code_is_usable(code)


def test_future_expiry_access_code_is_usable():
    code = SimpleNamespace(
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )

    assert access_codes.code_is_usable(code)
