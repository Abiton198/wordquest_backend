"""WordQuest token pricing and bonus-token calculations.

Commercial model:
    - One paid token costs the configured base price.
    - Bulk discount tiers are now BONUS TOKEN percentages.
    - Bonus tokens are rounded DOWN to whole tokens.
    - The customer always pays the full base price.
    - One credited token grants the configured number of puzzle plays.

All monetary calculations use integer cents.
"""

import json
from dataclasses import dataclass

from app.core.config import settings


@dataclass(frozen=True)
class TokenPriceQuote:
    """Immutable calculation result for a token purchase."""

    # Tokens purchased with the customer's money.
    tokens: int

    # Additional free tokens awarded as a package bonus.
    bonus_tokens: int

    # Total tokens the wallet will receive after verified payment.
    total_tokens: int

    # Total puzzle starts represented by all credited tokens.
    puzzles: int

    currency: str

    # Full amount before payment. No monetary discount is deducted.
    base_price_cents: int

    # Retained for compatibility with older frontend quote displays.
    # This percentage now represents the bonus-token percentage.
    discount_percent: int

    # Retained for compatibility. Monetary discounts are no longer used.
    discount_cents: int

    total_price_cents: int
    savings_cents: int

    # Effective costs are based on the full amount paid.
    price_per_token_cents: int
    price_per_puzzle_cents: int


def get_discount_tiers() -> list[dict]:
    """Load and validate the configured bonus-token percentage tiers."""
    try:
        tiers = json.loads(settings.token_discount_tiers)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "TOKEN_DISCOUNT_TIERS contains invalid JSON"
        ) from exc

    if not isinstance(tiers, list) or not tiers:
        raise ValueError("At least one bonus tier is required")

    validated = []

    for tier in tiers:
        try:
            minimum = int(tier["minimum_tokens"])
            bonus = int(tier["discount_percent"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                "Each bonus tier must contain valid minimum_tokens "
                "and discount_percent values"
            ) from exc

        if minimum < 1:
            raise ValueError("Minimum token quantity must be at least 1")

        if not 0 <= bonus <= 100:
            raise ValueError("Bonus percentage must be between 0 and 100")

        validated.append(
            {
                "minimum_tokens": minimum,
                "discount_percent": bonus,
            }
        )

    validated.sort(key=lambda item: item["minimum_tokens"])

    if validated[0]["minimum_tokens"] != 1:
        raise ValueError("The first bonus tier must start at 1 token")

    thresholds = [tier["minimum_tokens"] for tier in validated]

    if len(thresholds) != len(set(thresholds)):
        raise ValueError("Bonus tier thresholds must be unique")

    previous_bonus = -1

    for tier in validated:
        if tier["discount_percent"] < previous_bonus:
            raise ValueError(
                "Bonus percentages must not decrease as package size grows"
            )

        previous_bonus = tier["discount_percent"]

    return validated


def get_bonus_percent(token_quantity: int) -> int:
    """Return the applicable bonus percentage for a paid token quantity."""
    bonus_percent = 0

    for tier in get_discount_tiers():
        if token_quantity >= tier["minimum_tokens"]:
            bonus_percent = tier["discount_percent"]
        else:
            break

    return bonus_percent


def calculate_token_quote(token_quantity: int) -> TokenPriceQuote:
    """Calculate the full-price package and its additional bonus tokens.

    The configured percentage is applied to paid tokens, not the final
    token total. Fractional bonus tokens are discarded.

    Example:
        201 paid tokens at a 10% bonus rate:
        201 * 10 // 100 = 20 bonus tokens.
        The wallet receives 221 tokens after verified payment.
    """
    if isinstance(token_quantity, bool) or not isinstance(token_quantity, int):
        raise ValueError("Token quantity must be a whole number")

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

    # The full base price is payable. No money discount is subtracted.
    base_price = token_quantity * settings.token_base_price_cents

    # Enforce the minimum against the actual full amount payable.
    if base_price < settings.min_purchase_cents:
        raise ValueError(
            "The minimum purchase amount is "
            f"{settings.min_purchase_cents / 100:.2f} "
            f"{settings.token_currency}"
        )

    bonus_percent = get_bonus_percent(token_quantity)

    # Round DOWN so the customer receives only whole bonus tokens.
    bonus_tokens = token_quantity * bonus_percent // 100

    total_tokens = token_quantity + bonus_tokens
    puzzle_quantity = total_tokens * settings.puzzles_per_token

    # The customer pays the full base price.
    total_price = base_price

    return TokenPriceQuote(
        tokens=token_quantity,
        bonus_tokens=bonus_tokens,
        total_tokens=total_tokens,
        puzzles=puzzle_quantity,
        currency=settings.token_currency,
        base_price_cents=base_price,
        discount_percent=bonus_percent,
        discount_cents=0,
        total_price_cents=total_price,
        savings_cents=0,
        price_per_token_cents=(
            total_price + total_tokens // 2
        ) // total_tokens,
        price_per_puzzle_cents=(
            total_price + puzzle_quantity // 2
        ) // puzzle_quantity,
    )


def calculate_token_quote_for_budget(
    amount_cents: int,
) -> TokenPriceQuote:
    """Calculate the largest eligible package within a spending budget.

    The customer's entered amount is a maximum spending budget.
    The backend calculates the whole paid-token quantity and then applies
    the appropriate bonus tier.

    The actual checkout amount is the calculated package price.
    """
    if isinstance(amount_cents, bool) or not isinstance(amount_cents, int):
        raise ValueError("The spending amount must be a whole number of cents")

    if amount_cents < settings.min_purchase_cents:
        raise ValueError(
            "The minimum purchase amount is "
            f"{settings.min_purchase_cents / 100:.2f} "
            f"{settings.token_currency}"
        )

    if settings.token_base_price_cents < 1:
        raise ValueError("Token base price must be greater than zero")

    # Calculate the maximum whole paid-token quantity affordable.
    quantity = min(
        amount_cents // settings.token_base_price_cents,
        10000,
    )

    if quantity < 1:
        raise ValueError("Your budget cannot purchase a token")

    quote = calculate_token_quote(quantity)

    if quote.total_price_cents > amount_cents:
        raise ValueError("Calculated package exceeds the spending budget")

    return quote
