"""Tests for WordQuest's PayFast checkout and ITN helpers.

These tests are deliberately offline:
- No real PayFast requests are made.
- No DNS lookups are made.
- No merchant credentials are required.
"""

import hashlib
from urllib.parse import quote_plus

import pytest

from app.services import payfast


def _expected_itn_signature(
    pairs: list[tuple[str, str]],
    passphrase: str | None = None,
) -> str:
    """Create an independent expected ITN signature for test assertions."""
    parts = []

    for key, value in pairs:
        if key.lower() == "signature":
            break

        # Blank values are intentionally retained for ITN signatures.
        parts.append(f"{key}={quote_plus(str(value), safe='')}")

    if passphrase is not None:
        parts.append(
            f"passphrase={quote_plus(passphrase, safe='')}"
        )

    return hashlib.md5("&".join(parts).encode("utf-8")).hexdigest()


def test_checkout_signature_omits_blank_values():
    """Checkout signing should omit empty fields."""
    pairs = [
        ("merchant_id", "10000100"),
        ("email_address", ""),
        ("item_name", "WordQuest 10 Tokens"),
    ]

    actual = payfast.generate_signature(pairs)

    expected_string = (
        "merchant_id=10000100&"
        "item_name=WordQuest+10+Tokens"
    )
    expected = hashlib.md5(
        expected_string.encode("utf-8")
    ).hexdigest()

    assert actual == expected


def test_checkout_signature_preserves_field_order():
    """Changing checkout field order should change its signature."""
    first = [
        ("merchant_id", "10000100"),
        ("amount", "20.00"),
        ("item_name", "WordQuest Tokens"),
    ]
    second = [
        ("merchant_id", "10000100"),
        ("item_name", "WordQuest Tokens"),
        ("amount", "20.00"),
    ]

    assert payfast.generate_signature(first) != (
        payfast.generate_signature(second)
    )


def test_itn_signature_includes_blank_fields(monkeypatch):
    """ITN signing should retain submitted fields with blank values."""
    monkeypatch.setattr(payfast.settings, "payfast_passphrase", None)
    pairs = [
        ("merchant_id", "10000100"),
        ("email_address", ""),
        ("amount_gross", "20.00"),
    ]

    expected = _expected_itn_signature(pairs)

    assert payfast.verify_itn_signature(pairs, expected)


def test_itn_signature_stops_at_signature_field(monkeypatch):
    """Fields after the signature field are not included in ITN signing."""
    monkeypatch.setattr(payfast.settings, "payfast_passphrase", None)
    supplied_pairs = [
        ("merchant_id", "10000100"),
        ("amount_gross", "20.00"),
        ("signature", "ignored-signature-value"),
        ("custom_str1", "field-after-signature"),
    ]

    # The independent expected signature includes only fields before
    # the signature field, matching PayFast's documented ITN example.
    expected = _expected_itn_signature([
        ("merchant_id", "10000100"),
        ("amount_gross", "20.00"),
    ])

    assert payfast.verify_itn_signature(supplied_pairs, expected)


def test_itn_signature_rejects_invalid_signature():
    """An incorrect signature must never be accepted."""
    pairs = [
        ("merchant_id", "10000100"),
        ("amount_gross", "20.00"),
    ]

    assert not payfast.verify_itn_signature(
        pairs,
        "not-a-valid-signature",
    )


def test_itn_signature_uses_configured_passphrase(monkeypatch):
    """The configured merchant passphrase must be part of ITN signing."""
    monkeypatch.setattr(
        payfast.settings,
        "payfast_passphrase",
        "test-secret-passphrase",
    )

    pairs = [
        ("merchant_id", "10000100"),
        ("amount_gross", "20.00"),
    ]

    expected = _expected_itn_signature(
        pairs,
        "test-secret-passphrase",
    )

    assert payfast.verify_itn_signature(pairs, expected)


def test_itn_signature_rejects_signature_without_correct_passphrase(
    monkeypatch,
):
    """A signature made without the configured passphrase must fail."""
    monkeypatch.setattr(
        payfast.settings,
        "payfast_passphrase",
        "test-secret-passphrase",
    )

    pairs = [
        ("merchant_id", "10000100"),
        ("amount_gross", "20.00"),
    ]

    signature_without_passphrase = _expected_itn_signature(pairs)

    assert not payfast.verify_itn_signature(
        pairs,
        signature_without_passphrase,
    )


@pytest.mark.parametrize(
    "source_ip",
    [
        "197.97.145.144",
        "197.97.145.159",
        "41.74.179.192",
        "41.74.179.223",
        "102.216.36.0",
        "102.216.36.15",
        "102.216.36.128",
        "102.216.36.143",
        "144.126.193.139",
    ],
)
def test_payfast_published_source_ips_are_accepted(source_ip):
    """Published PayFast IP addresses and network boundaries are accepted."""
    assert payfast.is_valid_payfast_source_ip(source_ip)


@pytest.mark.parametrize(
    "source_ip",
    [
        None,
        "",
        "not-an-ip-address",
        "127.0.0.1",
        "8.8.8.8",
        "197.97.145.143",
        "197.97.145.160",
        "41.74.179.191",
        "41.74.179.224",
        "102.216.36.16",
        "102.216.36.127",
        "102.216.36.144",
        "144.126.193.140",
    ],
)
def test_unlisted_source_ips_are_rejected_without_dns(
    monkeypatch,
    source_ip,
):
    """Unknown addresses must fail when DNS has no matching PayFast IP."""
    monkeypatch.setattr(
        payfast.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [],
    )

    assert not payfast.is_valid_payfast_source_ip(source_ip)
