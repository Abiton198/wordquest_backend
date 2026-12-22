"""Add shareable access codes and device grants.

Revision ID: c4a8d91e62bf
Revises: af46b61da241

This migration adds:
- Access codes owned by registered players.
- Device grants so a device can remember an activated code.
- Puzzle-play references to identify code-funded puzzle starts.
- New access types for prepaid and shared-wallet code usage.
"""

from alembic import op
import sqlalchemy as sa


revision = "c4a8d91e62bf"
down_revision = "af46b61da241"
branch_labels = None
depends_on = None


def upgrade():
    """Create access-code tables and extend puzzle-play tracking."""

    # Each code belongs to a registered owner. The database stores only
    # a keyed hash, never the six-digit code itself.
    op.create_table(
        "access_codes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_player_id", sa.String(length=36), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("mode", sa.String(length=20), nullable=False),
        sa.Column("label", sa.String(length=80), nullable=True),
        sa.Column(
            "allocated_credits",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "remaining_credits",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "used_credits",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "mode IN ('prepaid', 'shared_wallet')",
            name="ck_access_codes_mode",
        ),
        sa.CheckConstraint(
            "("
            "mode = 'shared_wallet' AND allocated_credits = 0 "
            "AND remaining_credits = 0"
            ") OR ("
            "mode = 'prepaid' AND allocated_credits >= 0 "
            "AND remaining_credits >= 0 AND used_credits >= 0 "
            "AND allocated_credits = remaining_credits + used_credits"
            ")",
            name="ck_access_codes_credit_accounting",
        ),
        sa.CheckConstraint(
            "allocated_credits >= 0 AND remaining_credits >= 0 "
            "AND used_credits >= 0",
            name="ck_access_codes_credits_nonnegative",
        ),
        sa.ForeignKeyConstraint(
            ["owner_player_id"],
            ["player_accounts.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code_hash", name="uq_access_codes_code_hash"),
    )

    op.create_index(
        "ix_access_codes_owner_created",
        "access_codes",
        ["owner_player_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_access_codes_active_expiry",
        "access_codes",
        ["is_active", "expires_at"],
        unique=False,
    )

    # A grant remembers that a device has activated a code. The code is
    # still checked on every puzzle start, so revocation takes effect.
    op.create_table(
        "device_access_grants",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("device_id", sa.String(length=36), nullable=False),
        sa.Column("access_code_id", sa.String(length=36), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["player_devices.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["access_code_id"],
            ["access_codes.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "device_id",
            "access_code_id",
            name="uq_device_access_grants_device_code",
        ),
    )

    op.create_index(
        "ix_device_access_grants_device_active",
        "device_access_grants",
        ["device_id", "is_active"],
        unique=False,
    )
    op.create_index(
        "ix_device_access_grants_code",
        "device_access_grants",
        ["access_code_id"],
        unique=False,
    )

    # Record the code used for each code-funded puzzle. Existing rows remain
    # valid because this new reference is nullable.
    op.add_column(
        "puzzle_plays",
        sa.Column("access_code_id", sa.String(length=36), nullable=True),
    )
    op.create_foreign_key(
        "fk_puzzle_plays_access_code_id_access_codes",
        "puzzle_plays",
        "access_codes",
        ["access_code_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_puzzle_plays_access_code_created",
        "puzzle_plays",
        ["access_code_id", "created_at"],
        unique=False,
    )

    # Extend the allowed values without changing existing free/token records.
    op.drop_constraint(
        "ck_puzzle_plays_access_type",
        "puzzle_plays",
        type_="check",
    )
    op.create_check_constraint(
        "ck_puzzle_plays_access_type",
        "puzzle_plays",
        "access_type IN ('free', 'token', 'code_prepaid', 'code_wallet')",
    )


def downgrade():
    """Remove access-code support and restore the original access types."""

    op.drop_constraint(
        "ck_puzzle_plays_access_type",
        "puzzle_plays",
        type_="check",
    )
    op.create_check_constraint(
        "ck_puzzle_plays_access_type",
        "puzzle_plays",
        "access_type IN ('free', 'token')",
    )

    op.drop_index(
        "ix_puzzle_plays_access_code_created",
        table_name="puzzle_plays",
    )
    op.drop_constraint(
        "fk_puzzle_plays_access_code_id_access_codes",
        "puzzle_plays",
        type_="foreignkey",
    )
    op.drop_column("puzzle_plays", "access_code_id")

    op.drop_index(
        "ix_device_access_grants_code",
        table_name="device_access_grants",
    )
    op.drop_index(
        "ix_device_access_grants_device_active",
        table_name="device_access_grants",
    )
    op.drop_table("device_access_grants")

    op.drop_index(
        "ix_access_codes_active_expiry",
        table_name="access_codes",
    )
    op.drop_index(
        "ix_access_codes_owner_created",
        table_name="access_codes",
    )
    op.drop_table("access_codes")
