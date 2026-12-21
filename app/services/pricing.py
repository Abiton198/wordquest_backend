
"""Configurable WordQuest token pricing and checkout calculations.

All monetary values are calculated in the smallest currency unit:
for ZAR, this means cents.

The pricing tiers are loaded from configuration, allowing the business to
adjust token prices and bulk discounts without changing this service.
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
    base_price_cents: int
    discount_percent: int
    discount_cents: int
    total_price_cents: int
    savings_cents: int


def get_discount_tiers() -> list[dict]:
    """Read and validate the configured token discount tiers.

    Returns:
        Discount tiers sorted by minimum token quantity.

    Raises:
        ValueError: If the configuration is malformed or contains invalid
            discount percentages.
    """
    try:
        tiers = json.loads(settings.token_discount_tiers)
    except json.JSONDecodeError as exc:
        raise ValueError("TOKEN_DISCOUNT_TIERS contains invalid JSON") from exc

    if not isinstance(tiers, list) or not tiers:
        raise ValueError("At least one token discount tier is required")

    validated = []

    for tier in tiers:
        minimum = int(tier["minimum_tokens"])
        discount = int(tier["discount_percent"])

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

    # A larger package must not accidentally receive a smaller discount.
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
        token_quantity: Number of tokens the player wants to purchase.

    Returns:
        TokenPriceQuote containing token count, puzzle count, base price,
        discount, savings and final payable amount.

    Raises:
        ValueError: If the requested quantity is invalid or exceeds the
            permitted checkout quantity.
    """
    if token_quantity < 1:
        raise ValueError("You must purchase at least one token")

    if token_quantity > 10000:
        raise ValueError("The requested token quantity is too large")

    if settings.token_base_price_cents < 1:
        raise ValueError("Token base price must be greater than zero")

    if settings.puzzles_per_token < 1:
        raise ValueError("Puzzles per token must be at least one")

    tiers = get_discount_tiers()

    discount_percent = 0

    for tier in tiers:
        if token_quantity >= tier["minimum_tokens"]:
            discount_percent = tier["discount_percent"]
        else:
            break

    base_price = token_quantity * settings.token_base_price_cents

    # Round the discount to the nearest cent.
    discount_cents = round(base_price * discount_percent / 100)

    final_price = base_price - discount_cents

    return TokenPriceQuote(
        tokens=token_quantity,
        puzzles=token_quantity * settings.puzzles_per_token,
        currency=settings.token_currency,
        base_price_cents=base_price,
        discount_percent=discount_percent,
        discount_cents=discount_cents,
        total_price_cents=final_price,
        savings_cents=discount_cents,
    )
