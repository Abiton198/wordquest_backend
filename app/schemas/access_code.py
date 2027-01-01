"""Public request and response schemas for shareable access codes."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AccessCodeCreateRequest(BaseModel):
    """Create either a prepaid code or a shared-wallet code.

    Prepaid codes require a positive number of credits.
    Shared-wallet codes do not reserve credits.
    """

    mode: Literal["prepaid", "shared_wallet"]
    label: str | None = Field(default=None, max_length=80)
    credits: int | None = Field(default=None, ge=1, le=100000)
    max_members: int | None = Field(default=None, ge=1, le=100000)
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def validate_mode(self):
        if self.mode == "prepaid" and self.credits is None:
            raise ValueError("Prepaid codes require a credit allocation.")

        if self.mode == "shared_wallet" and self.credits is not None:
            raise ValueError("Shared-wallet codes cannot have an allocation.")

        if self.mode != "shared_wallet" and self.max_members is not None:
            raise ValueError(
                "Membership limits are available only for Shared Wallet codes."
            )

        if self.expires_at is not None and self.expires_at.tzinfo is None:
            raise ValueError("Expiration timestamps must include a timezone.")

        return self


class AccessCodeActivationRequest(BaseModel):
    """Six-digit code submitted by a device."""

    code: str = Field(pattern=r"^[0-9]{6}$")


class AccessCodeMemberRead(BaseModel):
    """Safe owner-visible usage details for one enrolled Shared Wallet member.

    Account identifiers and email addresses are deliberately excluded.
    puzzle_count counts successful puzzle starts funded by this code.
    """

    display_name: str
    enrolled_at: datetime
    last_used_at: datetime | None
    puzzle_count: int = 0


class AccessCodeRead(BaseModel):
    """Owner-visible code details. The secret code is never included."""

    id: str
    mode: str
    label: str | None
    max_members: int | None
    allocated_credits: int
    remaining_credits: int
    used_credits: int
    is_active: bool
    expires_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime

    # These fields are populated by the owner list endpoint for Shared
    # Wallet codes. They remain empty for prepaid codes and create/refresh
    # responses, preserving compatibility with those existing operations.
    member_count: int = 0
    members: list[AccessCodeMemberRead] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class AccessCodeCreatedRead(AccessCodeRead):
    """Creation/refresh response. Plaintext code is returned only once."""

    code: str


class AccessCodeActivationRead(BaseModel):
    """Safe device-facing activation status."""

    active: bool
    mode: Literal["prepaid", "shared_wallet"] | None = None
    label: str | None = None
    remaining_credits: int | None = None
    message: str


class AccessCodeActionRead(BaseModel):
    """Simple response for revoke/deactivate actions."""

    success: bool
    message: str
    refunded_credits: int = 0

class VoucherCreateRequest(BaseModel):
    """Create a single-use voucher transferring whole tokens on redemption.

    Creating a voucher does not reserve or deduct tokens. The owner's wallet
    is debited only when another registered account successfully redeems it.
    """

    tokens: int = Field(ge=1, le=100000)
    label: str | None = Field(default=None, max_length=80)
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def validate_expiration(self):
        if self.expires_at is not None and self.expires_at.tzinfo is None:
            raise ValueError("Expiration timestamps must include a timezone.")
        return self


class VoucherCreatedRead(BaseModel):
    """Creation response; plaintext code is returned only once."""

    id: str
    mode: Literal["token_voucher"]
    label: str | None
    voucher_tokens: int
    is_active: bool
    expires_at: datetime | None
    created_at: datetime
    code: str


class VoucherRead(BaseModel):
    """Owner-facing voucher status without exposing account identifiers."""

    id: str
    label: str | None
    voucher_tokens: int
    is_active: bool
    expires_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    redeemed_at: datetime | None
    redeemed_by_display_name: str | None
    status: Literal["active", "redeemed", "revoked", "expired"]


class VoucherRedeemRequest(BaseModel):
    """Six-digit voucher code submitted by a signed-in account."""

    code: str = Field(pattern=r"^[0-9]{6}$")


class VoucherRedeemRead(BaseModel):
    """Result of a successful whole-token transfer."""

    success: bool
    message: str
    tokens_transferred: int
    owner_display_name: str | None = None
