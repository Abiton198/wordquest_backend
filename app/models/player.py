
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

    access_type identifies whether the player used:
        - free: one device free-play allowance.
        - token: one allocated purchased puzzle credit.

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
            "access_type IN ('free', 'token')",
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
