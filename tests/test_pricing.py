"""Tests for WordQuest token pricing and minimum purchase rules."""

import pytest

from app.core.config import settings
from app.services.pricing import calculate_token_quote


@pytest.fixture(autouse=True)
def configure_test_pricing(monkeypatch):
    """Use the existing WordQuest pricing structure in isolated tests."""
    monkeypatch.setattr(settings, "token_base_price_cents", 50)
    monkeypatch.setattr(settings, "token_currency", "ZAR")
    monkeypatch.setattr(settings, "puzzles_per_token", 2)
    monkeypatch.setattr(settings, "min_purchase_cents", 2000)


def test_purchase_below_r20_after_discount_is_rejected():
    """40 tokens cost R18 after the 10% discount."""
    with pytest.raises(ValueError, match="minimum purchase amount"):
        calculate_token_quote(40)


def test_purchase_at_minimum_after_discount_is_accepted():
    """45 tokens cost R20.25 after the 10% discount."""
    quote = calculate_token_quote(45)

    assert quote.tokens == 45
    assert quote.puzzles == 90
    assert quote.base_price_cents == 2250
    assert quote.discount_percent == 2
    assert quote.discount_cents == 45
    assert quote.total_price_cents == 2205


def test_purchase_above_minimum_is_accepted():
    """50 tokens cost R21.25 after the 15% discount."""
    quote = calculate_token_quote(50)

    assert quote.tokens == 50
    assert quote.total_price_cents == 2375
    assert quote.discount_percent == 5


def test_exactly_r20_purchase_is_accepted(monkeypatch):
    """A package whose discounted amount is exactly R20 is valid."""
    monkeypatch.setattr(
        settings,
        "token_discount_tiers",
        '[{"minimum_tokens":1,"discount_percent":20}]',
    )

    quote = calculate_token_quote(50)

    assert quote.base_price_cents == 2500
    assert quote.discount_cents == 500
    assert quote.total_price_cents == 2000


def test_token_price_and_discount_tiers_remain_unchanged():
    """The configured base price and discount tiers are preserved."""
    assert settings.token_base_price_cents == 50
    assert settings.token_discount_tiers == (
        '[{"minimum_tokens":1,"discount_percent":0},'
        '{"minimum_tokens":10,"discount_percent":2},'
        '{"minimum_tokens":50,"discount_percent":5},'
        '{"minimum_tokens":100,"discount_percent":10},'
        '{"minimum_tokens":200,"discount_percent":18},'
        '{"minimum_tokens":500,"discount_percent":25}]'
    )
