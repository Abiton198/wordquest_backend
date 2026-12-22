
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

from pydantic import BaseModel, ConfigDict, Field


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
    """Requested token quantity for a checkout price estimate.

    The upper limit protects the pricing endpoint against unreasonable
    requests. Actual pricing and discount rules remain server-controlled.
    """

    tokens: int = Field(ge=1, le=10000)

class TokenQuoteRead(BaseModel):
    """Complete purchase quote returned before checkout.

    All monetary values are expressed in the smallest currency unit.
    For ZAR, these values are cents.

    price_per_token_cents:
        Effective price per token after any applicable discount.

    price_per_puzzle_cents:
        Effective price per puzzle start after any applicable discount.

    The quote does not process payment or credit a wallet.
    """

    tokens: int
    puzzles: int
    currency: str

    base_price_cents: int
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
