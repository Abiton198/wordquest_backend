
"""Player, device, wallet and puzzle-play database models.

WordQuest separates registered player accounts from browser/device identities.

A guest can play without registering. Each device receives its own free-play
allowance. When a guest links a Firebase account, the device is associated
with that account without resetting its existing free-play count.

Purchased tokens are stored separately from allocated puzzle credits:
    - balance: whole purchased tokens not yet exchanged for puzzle credits.
    - puzzle_credits_remaining: puzzle plays already allocated from tokens.

One token is exchanged for the configured number of puzzle credits.

Every whole-token deduction is recorded in TokenTransaction. Every successful
puzzle start is recorded in PuzzlePlay.

PuzzlePlay also stores a unique idempotency key and request fingerprint.
This prevents a retried API request from consuming another free play or token.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def new_id() -> str:
    """Generate a UUID string for a database primary key."""
    return str(uuid.uuid4())


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class PlayerAccount(Base):
    """A registered WordQuest player authenticated through Firebase."""

    __tablename__ = "player_accounts"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=new_id,
    )

    firebase_uid: Mapped[str] = mapped_column(
        String(128),
        unique=True,
        index=True,
        nullable=False,
    )

    email: Mapped[str | None] = mapped_column(
        String(254),
        nullable=True,
        index=True,
    )

    display_name: Mapped[str | None] = mapped_column(
        String(120),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    devices: Mapped[list["PlayerDevice"]] = relationship(
        back_populates="player",
    )

    wallet: Mapped["TokenWallet | None"] = relationship(
        back_populates="player",
        uselist=False,
        cascade="all, delete-orphan",
    )

    transactions: Mapped[list["TokenTransaction"]] = relationship(
        back_populates="player",
    )


class PlayerDevice(Base):
    """A browser/device identity used to track free puzzle allowances.

    The original random device token is returned once. Only its SHA-256
    hash is stored in the database.
    """

    __tablename__ = "player_devices"

    __table_args__ = (
        CheckConstraint(
            "free_plays_used >= 0",
            name="ck_player_devices_free_plays_nonnegative",
        ),
        Index(
            "ix_player_devices_player_id",
            "player_id",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=new_id,
    )

    player_id: Mapped[str | None] = mapped_column(
        ForeignKey("player_accounts.id", ondelete="SET NULL"),
        nullable=True,
    )

    device_token_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        nullable=False,
        index=True,
    )

    free_plays_used: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )

    player: Mapped[PlayerAccount | None] = relationship(
        back_populates="devices",
    )


class TokenWallet(Base):
    """Purchased tokens and allocated puzzle credits for a player.

    Puzzle credits are stored separately because one token provides two
    puzzle starts. A player must not lose the second play after using the
    first one.
    """

    __tablename__ = "token_wallets"

    __table_args__ = (
        CheckConstraint(
            "balance >= 0",
            name="ck_token_wallets_balance_nonnegative",
        ),
        CheckConstraint(
            "puzzle_credits_remaining >= 0",
            name="ck_token_wallets_puzzle_credits_nonnegative",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=new_id,
    )

    player_id: Mapped[str] = mapped_column(
        ForeignKey("player_accounts.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )

    balance: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    puzzle_credits_remaining: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )

    player: Mapped[PlayerAccount] = relationship(
        back_populates="wallet",
    )

    transactions: Mapped[list["TokenTransaction"]] = relationship(
        back_populates="wallet",
    )


class TokenTransaction(Base):
    """Immutable ledger entry for every whole-token wallet adjustment.

    Positive amounts represent token credits.
    Negative amounts represent token deductions.

    The unique idempotency key prevents duplicate processing of the same
    token transaction.
    """

    __tablename__ = "token_transactions"

    __table_args__ = (
        UniqueConstraint(
            "idempotency_key",
            name="uq_token_transactions_idempotency",
        ),
        Index(
            "ix_token_transactions_player_created",
            "player_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=new_id,
    )

    player_id: Mapped[str] = mapped_column(
        ForeignKey("player_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    wallet_id: Mapped[str] = mapped_column(
        ForeignKey("token_wallets.id", ondelete="CASCADE"),
        nullable=False,
    )

    amount: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    transaction_type: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    description: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    idempotency_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    metadata_json: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    player: Mapped[PlayerAccount] = relationship(
        back_populates="transactions",
    )

    wallet: Mapped[TokenWallet] = relationship(
        back_populates="transactions",
    )


class PuzzlePlay(Base):
    """One successfully started puzzle, with its access and retry information.

    A PuzzlePlay row is created only after the puzzle has been generated
    successfully.

    access_type identifies how the puzzle was funded:
        - free: one device free-play allowance.
        - token: one personal wallet puzzle credit.
        - code_prepaid: one reserved prepaid-code puzzle credit.
        - code_wallet: one puzzle credit from a Shared Wallet owner's wallet.

    idempotency_key is supplied by the frontend and must remain the same
    when retrying the same start request.

    request_hash prevents the same key from being reused with a different
    puzzle request.

    Each puzzle can have only one PuzzlePlay record in this initial design.
    """

    __tablename__ = "puzzle_plays"

    __table_args__ = (
        UniqueConstraint(
            "idempotency_key",
            name="uq_puzzle_plays_idempotency",
        ),
        UniqueConstraint(
            "puzzle_id",
            name="uq_puzzle_plays_puzzle",
        ),
        CheckConstraint(
            "access_type IN ('free', 'token', 'code_prepaid', 'code_wallet')",
            name="ck_puzzle_plays_access_type",
        ),
        Index(
            "ix_puzzle_plays_device_created",
            "device_id",
            "created_at",
        ),
        Index(
            "ix_puzzle_plays_player_created",
            "player_id",
            "created_at",
        ),
        Index(
            "ix_puzzle_plays_access_code_created",
            "access_code_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=new_id,
    )

    puzzle_id: Mapped[str] = mapped_column(
        ForeignKey("puzzles.id", ondelete="CASCADE"),
        nullable=False,
    )

    player_id: Mapped[str | None] = mapped_column(
        ForeignKey("player_accounts.id", ondelete="SET NULL"),
        nullable=True,
    )

    device_id: Mapped[str] = mapped_column(
        ForeignKey("player_devices.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Set only when a puzzle is funded through a shared or prepaid access code.
    access_code_id: Mapped[str | None] = mapped_column(
        ForeignKey("access_codes.id", ondelete="SET NULL"),
        nullable=True,
    )

    access_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    idempotency_key: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    request_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )


class AccessCode(Base):
    """A shareable six-digit code owned and managed by a registered player.

    The plaintext code is shown only once when created or refreshed.
    Only its HMAC-SHA256 digest is stored in code_hash.

    Modes:
        prepaid: a fixed number of puzzle credits is reserved for this code.
        shared_wallet: each use consumes a puzzle credit from the owner's
            normal wallet. The code itself has no separate credit allocation.

    For prepaid codes, allocated_credits always equals the sum of remaining
    and used credits. For shared-wallet codes, used_credits is an audit count.
    """

    __tablename__ = "access_codes"

    __table_args__ = (
        UniqueConstraint("code_hash", name="uq_access_codes_code_hash"),
        CheckConstraint(
            "mode IN ('prepaid', 'shared_wallet', 'token_voucher')",
            name="ck_access_codes_mode",
        ),
        CheckConstraint(
            "max_members IS NULL OR max_members > 0",
            name="ck_access_codes_max_members_positive",
        ),
        CheckConstraint(
            "mode = 'shared_wallet' OR max_members IS NULL",
            name="ck_access_codes_member_limit_shared_only",
        ),
        CheckConstraint(
            "("
            "mode = 'shared_wallet' AND allocated_credits = 0 "
            "AND remaining_credits = 0 AND voucher_tokens = 0"
            ") OR ("
            "mode = 'prepaid' AND allocated_credits >= 0 "
            "AND remaining_credits >= 0 AND used_credits >= 0 "
            "AND allocated_credits = remaining_credits + used_credits "
            "AND voucher_tokens = 0"
            ") OR ("
            "mode = 'token_voucher' AND allocated_credits = 0 "
            "AND remaining_credits = 0 AND used_credits = 0 "
            "AND voucher_tokens > 0"
            ")",
            name="ck_access_codes_credit_accounting",
        ),
        CheckConstraint(
            "allocated_credits >= 0 AND remaining_credits >= 0 "
            "AND used_credits >= 0 AND voucher_tokens >= 0",
            name="ck_access_codes_credits_nonnegative",
        ),
        CheckConstraint(
            "("
            "redeemed_by_player_id IS NULL AND redeemed_at IS NULL"
            ") OR ("
            "redeemed_by_player_id IS NOT NULL AND redeemed_at IS NOT NULL "
            "AND is_active = false"
            ")",
            name="ck_access_codes_voucher_redemption_state",
        ),
        Index(
            "ix_access_codes_owner_created",
            "owner_player_id",
            "created_at",
        ),
        Index(
            "ix_access_codes_active_expiry",
            "is_active",
            "expires_at",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=new_id,
    )

    # The registered account that created and controls this code.
    owner_player_id: Mapped[str] = mapped_column(
        ForeignKey("player_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )

    # HMAC-SHA256 digest of the six-digit code; never store the raw code.
    code_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    # Either "prepaid" or "shared_wallet".
    mode: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    # Optional owner-friendly name, e.g. "Family" or "Friends".
    label: Mapped[str | None] = mapped_column(
        String(80),
        nullable=True,
    )

    # Shared Wallet membership limit.
    # NULL means unlimited; a positive integer caps unique enrolled accounts.
    # This field must remain NULL for prepaid codes and token vouchers.
    max_members: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    # Prepaid codes reserve credits from the owner's wallet.
    # Shared-wallet codes keep these two allocation fields at zero.
    allocated_credits: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    remaining_credits: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    # Counts successful puzzle starts made through this code.
    # Token vouchers keep this at zero; they transfer whole wallet tokens.
    used_credits: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    # Whole tokens represented by a single-use token voucher.
    # This is separate from puzzle-credit allocations used by prepaid codes.
    voucher_tokens: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    # Revocation is a soft state change so usage history remains available.
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    # A code may optionally stop working automatically after this timestamp.
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # A redeemed voucher is permanently associated with the receiving account.
    # RESTRICT in the database preserves this audit relationship.
    redeemed_by_player_id: Mapped[str | None] = mapped_column(
        ForeignKey("player_accounts.id", ondelete="RESTRICT"),
        nullable=True,
    )

    redeemed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )


class AccessCodeEnrollment(Base):
    """A registered account enrolled in a reusable Shared Wallet code.

    The unique access-code/account pair ensures that activating the same
    code again from another device does not consume another membership slot.

    Enrollment records are retained when a code is revoked or expires so
    the owner can still review the code's historical membership and usage.
    """

    __tablename__ = "access_code_enrollments"

    __table_args__ = (
        UniqueConstraint(
            "access_code_id",
            "player_id",
            name="uq_access_code_enrollments_code_player",
        ),
        Index(
            "ix_access_code_enrollments_code",
            "access_code_id",
        ),
        Index(
            "ix_access_code_enrollments_player",
            "player_id",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=new_id,
    )

    access_code_id: Mapped[str] = mapped_column(
        ForeignKey("access_codes.id", ondelete="CASCADE"),
        nullable=False,
    )

    player_id: Mapped[str] = mapped_column(
        ForeignKey("player_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )

    enrolled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    # Updated when this account successfully uses the Shared Wallet.
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class DeviceAccessGrant(Base):
    """Records that a browser/device has activated a particular access code.

    The grant avoids asking the player to re-enter the code for every puzzle.
    It is not a permanent bypass: puzzle generation must still check that the
    linked code is active, unexpired and has sufficient credits.

    A device may have multiple historical grants for different codes, but
    there can be only one row for each device/code pair.
    """

    __tablename__ = "device_access_grants"

    __table_args__ = (
        UniqueConstraint(
            "device_id",
            "access_code_id",
            name="uq_device_access_grants_device_code",
        ),
        Index(
            "ix_device_access_grants_device_active",
            "device_id",
            "is_active",
        ),
        Index(
            "ix_device_access_grants_code",
            "access_code_id",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=new_id,
    )

    device_id: Mapped[str] = mapped_column(
        ForeignKey("player_devices.id", ondelete="CASCADE"),
        nullable=False,
    )

    access_code_id: Mapped[str] = mapped_column(
        ForeignKey("access_codes.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Activating another code can deactivate the previous device grant.
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

class AccessCodeAttempt(Base):
    """Track failed access-code attempts without storing sensitive values.

    Each row represents a rate-limit bucket identified by a keyed hash
    derived from a device ID.

    The raw IP address and entered access code are never stored.

    A temporary lockout is applied after repeated failed attempts.
    Successful verification resets the failure counter.
    """

    __tablename__ = "access_code_attempts"

    __table_args__ = (
        UniqueConstraint(
            "attempt_key",
            name="uq_access_code_attempts_attempt_key",
        ),
        CheckConstraint(
            "failed_attempts >= 0",
            name="ck_access_code_attempts_nonnegative",
        ),
        Index(
            "ix_access_code_attempts_locked_until",
            "locked_until",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=new_id,
    )

    # Keyed digest of device identity.
    # Never store the original device token here.
    attempt_key: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    failed_attempts: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    window_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    last_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

class PuzzleProgress(Base):
    """Saved progress for one puzzle that a player has started.

    Each progress record belongs to exactly one PuzzlePlay. The PuzzlePlay
    remains the source of truth for whether the puzzle was charged.

    found_word_ids stores the IDs of PuzzleWord records already discovered.
    Keeping answer IDs (rather than only word text) preserves the exact
    answer positions in the original puzzle grid.

    completed_at remains NULL while the puzzle is unfinished. It is set
    only after every answer has been found.
    """

    __tablename__ = "puzzle_progress"

    __table_args__ = (
        UniqueConstraint(
            "puzzle_play_id",
            name="uq_puzzle_progress_puzzle_play",
        ),
        CheckConstraint(
            "words_found >= 0",
            name="ck_puzzle_progress_words_found_nonnegative",
        ),
        CheckConstraint(
            "total_words > 0",
            name="ck_puzzle_progress_total_words_positive",
        ),
        CheckConstraint(
            "words_found <= total_words",
            name="ck_puzzle_progress_words_found_lte_total",
        ),
        Index(
            "ix_puzzle_progress_completed_updated",
            "completed_at",
            "updated_at",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=new_id,
    )

    puzzle_play_id: Mapped[str] = mapped_column(
        ForeignKey("puzzle_plays.id", ondelete="CASCADE"),
        nullable=False,
    )

    # JSON stores the IDs of the exact answer records already found.
    found_word_ids: Mapped[list] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )

    words_found: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    total_words: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
