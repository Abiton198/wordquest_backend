
"""Pydantic request and response schemas for players and wallets.

These schemas define the public API contract for:
- Guest device registration.
- Registered player profiles.
- Linking guest devices to player accounts.
- Token wallet balances and remaining puzzle credits.
- Purchase quotes.
- Token transaction history.

The schemas deliberately distinguish whole tokens from puzzle credits.

One whole token provides settings.puzzles_per_token puzzle plays.
A player may also have unused puzzle credits from a previously purchased
token, so the frontend must display the combined puzzle equivalent.
"""

from datetime import datetime

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class GuestRegistrationRead(BaseModel):
    """Response returned when a guest device is registered.

    device_token is returned only when the server creates a new device
    credential. The frontend must securely retain it and send it in the
    X-Device-Token header on subsequent requests.
    """

    device_id: str
    device_token: str | None

    free_plays_total: int
    free_plays_used: int
    free_plays_remaining: int


class DeviceStatusRead(BaseModel):
    """Current registration and free-play status for a device.

    This response allows the frontend to determine whether the device
    is registered, whether it is linked to an account, and how many
    free puzzle plays remain.
    """

    device_id: str
    registered: bool
    linked_to_account: bool

    free_plays_total: int
    free_plays_used: int
    free_plays_remaining: int


class PlayerRead(BaseModel):
    """Public registered-player profile.

    Firebase authentication details and internal account credentials
    are deliberately excluded from this public response.
    """

    id: str
    email: str | None
    display_name: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PlayerLinkRead(BaseModel):
    """Response returned after linking a guest device to an account.

    The response includes both whole tokens and any remaining puzzle
    credits so that the frontend can immediately display the correct
    available puzzle-play balance.

    wallet_puzzle_equivalent is calculated as:

        wallet_balance * puzzles_per_token
        + wallet_puzzle_credits_remaining
    """

    player: PlayerRead
    device_id: str

    free_plays_remaining: int

    wallet_balance: int
    wallet_puzzle_credits_remaining: int
    wallet_puzzle_equivalent: int


class WalletRead(BaseModel):
    """Current registered-player token wallet.

    balance:
        Number of complete tokens remaining.

    puzzle_credits_remaining:
        Additional puzzle plays already paid for by a token but not
        yet consumed.

    puzzle_equivalent:
        Total puzzle plays available from the wallet, calculated as
        complete tokens multiplied by puzzles_per_token, plus the
        remaining puzzle credits.
    """

    balance: int
    puzzle_credits_remaining: int

    puzzles_per_token: int
    puzzle_equivalent: int

    currency: str


class TokenQuoteRequest(BaseModel):
    """Request a purchase quote using tokens or a spending budget.

    Exactly one of tokens or amount_cents must be supplied.
    The backend calculates all prices and applicable bonus tokens.
    """

    tokens: int | None = Field(
        default=None,
        ge=1,
        le=10000,
        description="Number of paid tokens requested.",
    )

    amount_cents: int | None = Field(
        default=None,
        ge=1,
        description="Maximum spending budget in cents (ZAR).",
    )

    @model_validator(mode="after")
    def validate_purchase_choice(self) -> Self:
        """Require exactly one purchase calculation method."""
        if (self.tokens is None) == (self.amount_cents is None):
            raise ValueError(
                "Provide either tokens or amount_cents, but not both."
            )
        return self


class TokenQuoteRead(BaseModel):
    """Complete purchase quote, including paid and bonus tokens.

    All monetary values are expressed in cents for ZAR.
    discount_percent is retained for backwards compatibility;
    bonus_percent is the preferred field for new frontend code.
    """

    tokens: int
    bonus_tokens: int
    total_tokens: int
    puzzles: int
    currency: str

    base_price_cents: int
    bonus_percent: int
    discount_percent: int
    discount_cents: int

    total_price_cents: int
    savings_cents: int

    price_per_token_cents: int
    price_per_puzzle_cents: int


class TokenTransactionRead(BaseModel):
    """A public wallet-ledger entry.

    This schema exposes the transaction amount, type, description and
    timestamp without exposing internal database metadata.
    """

    id: str
    amount: int
    transaction_type: str
    description: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
