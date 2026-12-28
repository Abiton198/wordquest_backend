
"""Configurable WordQuest token pricing and checkout calculations.

All monetary values use the smallest currency unit:
for ZAR, this means cents.

One token grants settings.puzzles_per_token puzzle starts.
The configured price, minimum purchase and bulk discounts can be
changed through environment variables without changing this service.

This module calculates quotes only. It does not process payments or
credit a player's wallet.
"""

import json
from dataclasses import dataclass

from app.core.config import settings


@dataclass(frozen=True)
class TokenPriceQuote:
    """Immutable calculation result for a token purchase."""

    tokens: int
    puzzles: int
    currency: str

    # Total before and after bulk discount.
    base_price_cents: int
    discount_percent: int
    discount_cents: int
    total_price_cents: int
    savings_cents: int

    # Unit prices displayed to the customer.
    price_per_token_cents: int
    price_per_puzzle_cents: int


def get_discount_tiers() -> list[dict]:
    """Read and validate the configured token discount tiers.

    Returns:
        Discount tiers sorted by minimum token quantity.

    Raises:
        ValueError: If the configuration is malformed or invalid.
    """
    try:
        tiers = json.loads(settings.token_discount_tiers)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "TOKEN_DISCOUNT_TIERS contains invalid JSON"
        ) from exc

    if not isinstance(tiers, list) or not tiers:
        raise ValueError("At least one token discount tier is required")

    validated = []

    for tier in tiers:
        try:
            minimum = int(tier["minimum_tokens"])
            discount = int(tier["discount_percent"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                "Each discount tier must contain valid minimum_tokens "
                "and discount_percent values"
            ) from exc

        if minimum < 1:
            raise ValueError("Minimum token quantity must be at least 1")

        if not 0 <= discount <= 100:
            raise ValueError("Discount must be between 0 and 100 percent")

        validated.append(
            {
                "minimum_tokens": minimum,
                "discount_percent": discount,
            }
        )

    validated.sort(key=lambda item: item["minimum_tokens"])

    if validated[0]["minimum_tokens"] != 1:
        raise ValueError("The first discount tier must start at 1 token")

    # Reject duplicate thresholds because their meaning would be unclear.
    thresholds = [item["minimum_tokens"] for item in validated]
    if len(thresholds) != len(set(thresholds)):
        raise ValueError("Discount tier token thresholds must be unique")

    # Larger packages must not receive a smaller discount.
    previous_discount = -1

    for tier in validated:
        if tier["discount_percent"] < previous_discount:
            raise ValueError(
                "Discount percentages must not decrease as package size grows"
            )

        previous_discount = tier["discount_percent"]

    return validated


def calculate_token_quote(token_quantity: int) -> TokenPriceQuote:
    """Calculate a complete purchase quote for a requested token quantity.

    Args:
        token_quantity:
            Number of tokens requested by the customer.

    Returns:
        TokenPriceQuote with token count, puzzle count, total amount,
        discount and effective unit prices.

    Raises:
        ValueError:
            If the quantity, configured price or minimum purchase is invalid.
    """
    if token_quantity < 1:
        raise ValueError("You must purchase at least one token")

    if token_quantity > 10000:
        raise ValueError("The requested token quantity is too large")

    if settings.token_base_price_cents < 1:
        raise ValueError("Token base price must be greater than zero")

    if settings.min_purchase_cents < 1:
        raise ValueError("Minimum purchase amount must be greater than zero")

    if settings.puzzles_per_token < 1:
        raise ValueError("Puzzles per token must be at least one")

    if not settings.token_currency:
        raise ValueError("TOKEN_CURRENCY must be configured")

    # Calculate the undiscounted amount first. The minimum purchase
    # will be checked against the final discounted amount below.
    base_price = token_quantity * settings.token_base_price_cents

    tiers = get_discount_tiers()

    discount_percent = 0

    for tier in tiers:
        if token_quantity >= tier["minimum_tokens"]:
            discount_percent = tier["discount_percent"]
        else:
            break

    # Integer arithmetic avoids floating-point currency errors.
    discount_cents = (
        base_price * discount_percent + 50
    ) // 100

    final_price = base_price - discount_cents

    # Enforce the minimum against the actual amount payable after discounts.
    # A quote below the configured minimum must never reach checkout.
    if final_price < settings.min_purchase_cents:
        raise ValueError(
            "The minimum purchase amount is "
            f"{settings.min_purchase_cents / 100:.2f} "
            f"{settings.token_currency}"
        )

    puzzle_quantity = token_quantity * settings.puzzles_per_token

    # Effective unit costs are rounded to the nearest cent.
    price_per_token = (
        final_price + token_quantity // 2
    ) // token_quantity

    price_per_puzzle = (
        final_price + puzzle_quantity // 2
    ) // puzzle_quantity

    return TokenPriceQuote(
        tokens=token_quantity,
        puzzles=puzzle_quantity,
        currency=settings.token_currency,
        base_price_cents=base_price,
        discount_percent=discount_percent,
        discount_cents=discount_cents,
        total_price_cents=final_price,
        savings_cents=discount_cents,
        price_per_token_cents=price_per_token,
        price_per_puzzle_cents=price_per_puzzle,
    )
