"""Add puzzle play tracking and wallet credits.

Revision ID: af46b61da241
Revises: 871331894fe8
"""

from alembic import op
import sqlalchemy as sa


revision = "af46b61da241"
down_revision = "871331894fe8"
branch_labels = None
depends_on = None


def upgrade():
    """Create puzzle-play tracking and extend token wallets."""

    op.create_table(
        "puzzle_plays",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("puzzle_id", sa.String(length=36), nullable=False),
        sa.Column("player_id", sa.String(length=36), nullable=True),
        sa.Column("device_id", sa.String(length=36), nullable=False),
        sa.Column("access_type", sa.String(length=20), nullable=False),
        sa.Column("idempotency_key", sa.String(length=100), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "access_type IN ('free', 'token')",
            name="ck_puzzle_plays_access_type",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["player_devices.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["player_id"],
            ["player_accounts.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["puzzle_id"],
            ["puzzles.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "idempotency_key",
            name="uq_puzzle_plays_idempotency",
        ),
        sa.UniqueConstraint(
            "puzzle_id",
            name="uq_puzzle_plays_puzzle",
        ),
    )

    op.create_index(
        "ix_puzzle_plays_device_created",
        "puzzle_plays",
        ["device_id", "created_at"],
        unique=False,
    )

    op.create_index(
        "ix_puzzle_plays_player_created",
        "puzzle_plays",
        ["player_id", "created_at"],
        unique=False,
    )

    op.add_column(
        "token_wallets",
        sa.Column(
            "puzzle_credits_remaining",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )

    op.create_check_constraint(
        "ck_token_wallets_puzzle_credits_nonnegative",
        "token_wallets",
        "puzzle_credits_remaining >= 0",
    )


def downgrade():
    """Remove puzzle-play tracking and wallet-credit support."""

    op.drop_constraint(
        "ck_token_wallets_puzzle_credits_nonnegative",
        "token_wallets",
        type_="check",
    )

    op.drop_column(
        "token_wallets",
        "puzzle_credits_remaining",
    )

    op.drop_index(
        "ix_puzzle_plays_player_created",
        table_name="puzzle_plays",
    )

    op.drop_index(
        "ix_puzzle_plays_device_created",
        table_name="puzzle_plays",
    )

    op.drop_table("puzzle_plays")
