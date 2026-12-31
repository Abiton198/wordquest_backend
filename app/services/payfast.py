"""PayFast custom checkout and Instant Transaction Notification helpers.

This module handles communication-format and security operations only.

It deliberately does not:
    - Create database purchases.
    - Change wallet balances.
    - Mark purchases as paid.
    - Trust browser redirects as proof of payment.

The payment router is responsible for those database operations after
all PayFast notification checks have succeeded.
"""

import hashlib
import hmac
import ipaddress
import socket
from collections.abc import Iterable
from urllib.parse import quote_plus

import httpx

from app.core.config import settings


# PayFast's official custom checkout and ITN validation endpoints.
SANDBOX_PROCESS_URL = "https://sandbox.payfast.co.za/eng/process"
LIVE_PROCESS_URL = "https://www.payfast.co.za/eng/process"

SANDBOX_VALIDATE_URL = (
    "https://sandbox.payfast.co.za/eng/query/validate"
)
LIVE_VALIDATE_URL = (
    "https://www.payfast.co.za/eng/query/validate"
)

# PayFast publishes these hostnames for notification source validation.
PAYFAST_HOSTNAMES = (
    "www.payfast.co.za",
    "w1w.payfast.co.za",
    "w2w.payfast.co.za",
    "sandbox.payfast.co.za",
)

# PayFast's published notification source IP ranges.
# Keep these aligned with the official developer documentation.
PAYFAST_IP_NETWORKS = (
    ipaddress.ip_network("197.97.145.144/28"),
    ipaddress.ip_network("41.74.179.192/27"),
    ipaddress.ip_network("102.216.36.0/28"),
    ipaddress.ip_network("102.216.36.128/28"),
)

PAYFAST_EXACT_IPS = {
    ipaddress.ip_address("144.126.193.139"),
}


class PayFastConfigurationError(Exception):
    """Raised when required PayFast merchant configuration is missing."""


class PayFastSignatureError(Exception):
    """Raised when a PayFast signature cannot be verified."""


def _encoded_parameter_string(
    pairs: Iterable[tuple[str, str]],
    passphrase: str | None = None,
) -> str:
    """Build PayFast's custom-integration signature parameter string.

    Important:
        The order of pairs is preserved. Custom checkout signatures
        must NOT be alphabetically sorted.

        Blank values are omitted. Values are trimmed and encoded using
        application/x-www-form-urlencoded conventions:
            - Spaces become '+'.
            - Percent-encoding uses uppercase hexadecimal characters.

    Args:
        pairs:
            Ordered field-name and field-value pairs.

        passphrase:
            Optional merchant passphrase appended after all fields.

    Returns:
        Encoded parameter string ready for MD5 hashing.
    """
    encoded_parts = []

    for key, value in pairs:
        if value is None:
            continue

        clean_value = str(value).strip()

        if clean_value == "":
            continue

        encoded_parts.append(
            f"{key}={quote_plus(clean_value, safe='')}"
        )

    if passphrase:
        encoded_parts.append(
            "passphrase="
            + quote_plus(passphrase.strip(), safe="")
        )

    return "&".join(encoded_parts)


def generate_signature(
    pairs: Iterable[tuple[str, str]],
    passphrase: str | None = None,
) -> str:
    """Generate a lowercase MD5 signature for PayFast custom integration.

    PayFast's custom checkout specification requires MD5 of the ordered,
    URL-encoded parameter string. This is not the PayFast REST API signing
    algorithm.

    Args:
        pairs:
            Ordered checkout or notification fields.

        passphrase:
            Optional configured merchant passphrase.

    Returns:
        Lowercase hexadecimal MD5 signature.
    """
    parameter_string = _encoded_parameter_string(
        pairs,
        passphrase,
    )

    return hashlib.md5(
        parameter_string.encode("utf-8")
    ).hexdigest()


def build_checkout_fields(
    *,
    merchant_payment_id: str,
    tokens: int,
    amount_cents: int,
    currency: str,
    email_address: str | None,
    bonus_tokens: int = 0,
) -> dict[str, str]:
    """Build signed fields for a one-time WordQuest token checkout.

    The amount and token quantity must come from the saved server-side
    purchase record, never from untrusted browser-supplied pricing data.

    Monetary values are converted from integer cents without floating-point
    arithmetic.

    Returns:
        A dictionary of hidden form fields for the PayFast checkout form.

    Raises:
        PayFastConfigurationError:
            If merchant credentials or the notification URL are missing.
        ValueError:
            If the purchase details are invalid.
    """
    if not settings.payfast_merchant_id:
        raise PayFastConfigurationError(
            "PayFast merchant ID is not configured."
        )

    if not settings.payfast_merchant_key:
        raise PayFastConfigurationError(
            "PayFast merchant key is not configured."
        )

    if not settings.payfast_notify_url:
        raise PayFastConfigurationError(
            "PayFast notification URL is not configured."
        )

    if tokens < 1 or amount_cents < 1 or bonus_tokens < 0:
        raise ValueError("Invalid token purchase amount or quantity.")

    # Calculate the complete promotional offer. Bonus tokens are free
    # promotional tokens and must never increase the checkout amount.
    total_tokens = tokens + bonus_tokens
    total_puzzle_plays = total_tokens * settings.puzzles_per_token

    if currency != "ZAR":
        raise ValueError(
            "WordQuest PayFast checkout currently supports ZAR only."
        )

    # Integer formatting avoids floating-point currency rounding errors.
    amount = f"{amount_cents // 100}.{amount_cents % 100:02d}"

    # Keep this field order aligned with PayFast's custom integration
    # documentation. Do not sort these fields alphabetically.
    fields: dict[str, str] = {
        "merchant_id": settings.payfast_merchant_id.strip(),
        "merchant_key": settings.payfast_merchant_key.strip(),
        "return_url": settings.payfast_return_url,
        "cancel_url": settings.payfast_cancel_url,
        "notify_url": settings.payfast_notify_url,
    }

    # Buyer email is optional, but useful for PayFast payment receipts.
    if email_address and email_address.strip():
        fields["email_address"] = email_address.strip()

    # Transaction fields are generated from the saved purchase.
    fields["m_payment_id"] = merchant_payment_id
    fields["amount"] = amount
    fields["item_name"] = f"WordQuest {total_tokens} Tokens"
    fields["item_description"] = (
        f"{tokens} paid tokens + {bonus_tokens} bonus tokens; "
        f"{total_tokens} total tokens; "
        f"{total_puzzle_plays} puzzle plays"
    )

    signature = generate_signature(
        fields.items(),
        settings.payfast_passphrase,
    )

    # Signature is added last and is not included in its own calculation.
    fields["signature"] = signature

    return fields


def _itn_parameter_string(
    pairs: Iterable[tuple[str, str]],
    passphrase: str | None = None,
) -> str:
    """Build the parameter string for a PayFast ITN signature.

    Unlike custom checkout signing, PayFast's ITN example includes
    blank submitted fields. The original submitted field order is
    preserved. Processing stops when the signature field is reached.

    The passphrase is appended after the submitted fields.
    """
    encoded_parts = []

    for key, value in pairs:
        # PayFast's documented ITN algorithm stops at the signature
        # field. Fields after it are not part of the signature string.
        if key.lower() == "signature":
            break

        # ITN fields are included even when their submitted value is blank.
        encoded_parts.append(
            f"{key}={quote_plus(str(value), safe='')}"
        )

    # Append a passphrase only when one is actually configured.
    # None, empty strings, and whitespace-only values mean no passphrase.
    if passphrase and passphrase.strip():
        encoded_parts.append(
            "passphrase=" + quote_plus(passphrase.strip(), safe="")
        )

    return "&".join(encoded_parts)


def verify_itn_signature(
    pairs: Iterable[tuple[str, str]],
    supplied_signature: str,
) -> bool:
    """Verify the signature received in a PayFast ITN notification.

    ITN uses a separate parameter-string calculation from checkout:
    blank submitted fields are retained, field order is preserved,
    and processing stops at the signature field.

    Constant-time comparison prevents timing-based signature guessing.
    """
    if not supplied_signature:
        return False

    parameter_string = _itn_parameter_string(
        pairs,
        settings.payfast_passphrase,
    )

    expected_signature = hashlib.md5(
        parameter_string.encode("utf-8")
    ).hexdigest()

    return hmac.compare_digest(
        expected_signature,
        supplied_signature.strip().lower(),
    )


def is_valid_payfast_source_ip(source_ip: str | None) -> bool:
    """Check whether a notification originates from a PayFast IP address.

    PayFast's documented hostnames are resolved dynamically instead of
    relying on a hardcoded IP list, which could become outdated.

    The request's client IP must be supplied by the trusted application
    server/proxy configuration. Do not trust an arbitrary browser-supplied
    X-Forwarded-For value.

    Returns:
        True if the source IP matches an address currently resolved
        from one of PayFast's documented hostnames.
    """
    if not source_ip:
        return False

    try:
        source = ipaddress.ip_address(source_ip.strip())

        # Normalize IPv4-mapped IPv6 addresses for comparison.
        if isinstance(source, ipaddress.IPv6Address):
            if source.ipv4_mapped:
                source = source.ipv4_mapped

    except ValueError:
        return False

    # First check PayFast's published static IP ranges.
    if source in PAYFAST_EXACT_IPS:
        return True

    if any(source in network for network in PAYFAST_IP_NETWORKS):
        return True

    # Retain DNS validation because PayFast also documents its
    # notification hostnames as valid sources.
    valid_addresses = set()

    for hostname in PAYFAST_HOSTNAMES:
        try:
            resolved = socket.getaddrinfo(
                hostname,
                443,
                type=socket.SOCK_STREAM,
            )

            for result in resolved:
                address = ipaddress.ip_address(result[4][0])

                if isinstance(address, ipaddress.IPv6Address):
                    if address.ipv4_mapped:
                        address = address.ipv4_mapped

                valid_addresses.add(address)

        except (socket.gaierror, OSError):
            # A temporary DNS failure must not make an unknown address
            # valid. Continue checking the remaining published hostnames.
            continue

    return source in valid_addresses


async def validate_itn_with_payfast(
    raw_body: bytes,
) -> bool:
    """Ask PayFast to independently validate the received ITN.

    The original URL-encoded request body is forwarded unchanged to
    PayFast's official validation endpoint.

    A notification is accepted only when PayFast responds with exactly
    'VALID' and a successful HTTP status.

    Network errors are allowed to propagate so the router can return
    a temporary server error and PayFast can retry the notification.
    """
    validation_url = (
        SANDBOX_VALIDATE_URL
        if settings.payfast_sandbox
        else LIVE_VALIDATE_URL
    )

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(15.0),
        follow_redirects=False,
    ) as client:
        response = await client.post(
            validation_url,
            content=raw_body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )

        response.raise_for_status()

    return response.text.strip() == "VALID"


def get_checkout_url() -> str:
    """Return the correct PayFast checkout URL for the current mode."""
    return (
        SANDBOX_PROCESS_URL
        if settings.payfast_sandbox
        else LIVE_PROCESS_URL
    )
