
"""Tests for WordQuest token pricing, bonus tokens and spending budgets."""

import pytest

from app.core.config import settings
from app.services.pricing import (
    calculate_token_quote,
    calculate_token_quote_for_budget,
)


@pytest.fixture(autouse=True)
def configure_test_pricing(monkeypatch):
    """Use predictable WordQuest pricing settings in isolated tests."""
    monkeypatch.setattr(settings, "token_base_price_cents", 50)
    monkeypatch.setattr(settings, "token_currency", "ZAR")
    monkeypatch.setattr(settings, "puzzles_per_token", 2)
    monkeypatch.setattr(settings, "min_purchase_cents", 2000)

    # These percentages award bonus tokens, not monetary discounts.
    monkeypatch.setattr(
        settings,
        "token_discount_tiers",
        (
            '[{"minimum_tokens":1,"discount_percent":0},'
            '{"minimum_tokens":10,"discount_percent":2},'
            '{"minimum_tokens":50,"discount_percent":5},'
            '{"minimum_tokens":100,"discount_percent":10},'
            '{"minimum_tokens":200,"discount_percent":18},'
            '{"minimum_tokens":500,"discount_percent":25}]'
        ),
    )


def test_purchase_below_r20_is_rejected():
    """39 tokens cost R19.50, below the R20 minimum."""
    with pytest.raises(ValueError, match="minimum purchase amount"):
        calculate_token_quote(39)


def test_purchase_at_exact_r20_minimum_is_accepted():
    """40 tokens cost exactly R20 and qualify for purchase."""
    quote = calculate_token_quote(40)

    assert quote.tokens == 40
    assert quote.bonus_tokens == 0
    assert quote.total_tokens == 40
    assert quote.puzzles == 80
    assert quote.base_price_cents == 2000
    assert quote.total_price_cents == 2000
    assert quote.discount_cents == 0
    assert quote.savings_cents == 0


def test_purchase_above_minimum_is_accepted():
    """50 tokens cost R25 and receive 2 bonus tokens."""
    quote = calculate_token_quote(50)

    assert quote.tokens == 50
    assert quote.bonus_tokens == 2
    assert quote.total_tokens == 52
    assert quote.puzzles == 104
    assert quote.base_price_cents == 2500
    assert quote.total_price_cents == 2500
    assert quote.discount_percent == 5
    assert quote.discount_cents == 0


def test_bonus_tokens_are_rounded_down():
    """Fractional bonus tokens are discarded."""
    quote = calculate_token_quote(45)

    assert quote.tokens == 45
    assert quote.discount_percent == 2
    assert quote.bonus_tokens == 0
    assert quote.total_tokens == 45
    assert quote.total_price_cents == 2250


def test_larger_purchase_receives_correct_bonus():
    """200 paid tokens receive an 18% bonus."""
    quote = calculate_token_quote(200)

    assert quote.tokens == 200
    assert quote.bonus_tokens == 36
    assert quote.total_tokens == 236
    assert quote.puzzles == 472
    assert quote.total_price_cents == 10000


def test_customer_pays_full_amount_without_money_discount():
    """Bonus tokens must never reduce the checkout amount."""
    quote = calculate_token_quote(100)

    assert quote.base_price_cents == 5000
    assert quote.total_price_cents == 5000
    assert quote.discount_cents == 0
    assert quote.savings_cents == 0
    assert quote.bonus_tokens == 10


def test_budget_purchase_calculates_maximum_whole_tokens():
    """A R100 budget buys 200 paid tokens plus 36 bonus tokens."""
    quote = calculate_token_quote_for_budget(10000)

    assert quote.tokens == 200
    assert quote.bonus_tokens == 36
    assert quote.total_tokens == 236
    assert quote.puzzles == 472
    assert quote.total_price_cents == 10000


def test_budget_purchase_does_not_exceed_budget():
    """The actual checkout amount must remain within the entered budget."""
    quote = calculate_token_quote_for_budget(10050)

    assert quote.tokens == 201
    assert quote.total_price_cents == 10050
    assert quote.total_price_cents <= 10050


def test_budget_below_minimum_is_rejected():
    """A spending budget below R20 cannot create a purchase."""
    with pytest.raises(ValueError, match="minimum purchase amount"):
        calculate_token_quote_for_budget(1999)


def test_budget_exactly_at_minimum_is_accepted():
    """A R20 budget buys exactly 40 paid tokens."""
    quote = calculate_token_quote_for_budget(2000)

    assert quote.tokens == 40
    assert quote.total_tokens == 40
    assert quote.total_price_cents == 2000


def test_token_quantity_must_be_a_whole_number():
    """Token quantities cannot contain fractions or booleans."""
    with pytest.raises(ValueError):
        calculate_token_quote(10.5)

    with pytest.raises(ValueError):
        calculate_token_quote(True)


def test_token_quantity_cannot_exceed_limit():
    """The maximum purchase quantity is 10,000 paid tokens."""
    with pytest.raises(ValueError, match="too large"):
        calculate_token_quote(10001)


def test_configured_pricing_remains_unchanged():
    """The base price and configured bonus tiers are preserved."""
    assert settings.token_base_price_cents == 50
    assert settings.token_currency == "ZAR"
    assert settings.puzzles_per_token == 2
    assert settings.min_purchase_cents == 2000
