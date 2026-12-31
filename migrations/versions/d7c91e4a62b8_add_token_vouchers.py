"""Add single-use whole-token vouchers to access codes.

Revision ID: d7c91e4a62b8
Revises: e82f4a91c6d3

Voucher codes transfer whole tokens from the owner to a recipient account.
They do not reserve wallet funds when created.
"""

from alembic import op
import sqlalchemy as sa


revision = "d7c91e4a62b8"
down_revision = "e82f4a91c6d3"
branch_labels = None
depends_on = None


def upgrade():
    # Add voucher-specific data. Existing access-code rows receive zero
    # voucher tokens and remain in their original modes.
    op.add_column(
        "access_codes",
        sa.Column(
            "voucher_tokens",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "access_codes",
        sa.Column(
            "redeemed_by_player_id",
            sa.String(length=36),
            nullable=True,
        ),
    )
    op.add_column(
        "access_codes",
        sa.Column(
            "redeemed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    # Preserve the identity of the recipient for voucher audit history.
    op.create_foreign_key(
        "fk_access_codes_redeemed_by_player",
        "access_codes",
        "player_accounts",
        ["redeemed_by_player_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    # Replace the original constraints with rules for all three code modes.
    op.drop_constraint(
        "ck_access_codes_mode",
        "access_codes",
        type_="check",
    )
    op.drop_constraint(
        "ck_access_codes_credit_accounting",
        "access_codes",
        type_="check",
    )
    op.drop_constraint(
        "ck_access_codes_credits_nonnegative",
        "access_codes",
        type_="check",
    )

    op.create_check_constraint(
        "ck_access_codes_mode",
        "access_codes",
        "mode IN ('prepaid', 'shared_wallet', 'token_voucher')",
    )
    op.create_check_constraint(
        "ck_access_codes_credit_accounting",
        "access_codes",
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
    )
    op.create_check_constraint(
        "ck_access_codes_credits_nonnegative",
        "access_codes",
        "allocated_credits >= 0 AND remaining_credits >= 0 "
        "AND used_credits >= 0 AND voucher_tokens >= 0",
    )
    op.create_check_constraint(
        "ck_access_codes_voucher_redemption_state",
        "access_codes",
        "("
        "("
        "redeemed_by_player_id IS NULL AND redeemed_at IS NULL"
        ") OR ("
        "redeemed_by_player_id IS NOT NULL AND redeemed_at IS NOT NULL "
        "AND is_active = false AND revoked_at IS NULL"
        ")"
        ") AND (revoked_at IS NULL OR is_active = false)",
    )


def downgrade():
    # A downgrade must never silently discard issued voucher history.
    connection = op.get_bind()
    voucher_count = connection.execute(
        sa.text(
            "SELECT COUNT(*) FROM access_codes "
            "WHERE mode = 'token_voucher'"
        )
    ).scalar_one()

    if voucher_count:
        raise RuntimeError(
            "Cannot downgrade token vouchers while voucher records exist. "
            "Preserve the voucher history or resolve it before downgrading."
        )

    op.drop_constraint(
        "ck_access_codes_voucher_redemption_state",
        "access_codes",
        type_="check",
    )
    op.drop_constraint(
        "ck_access_codes_credits_nonnegative",
        "access_codes",
        type_="check",
    )
    op.drop_constraint(
        "ck_access_codes_credit_accounting",
        "access_codes",
        type_="check",
    )
    op.drop_constraint(
        "ck_access_codes_mode",
        "access_codes",
        type_="check",
    )

    op.create_check_constraint(
        "ck_access_codes_mode",
        "access_codes",
        "mode IN ('prepaid', 'shared_wallet')",
    )
    op.create_check_constraint(
        "ck_access_codes_credit_accounting",
        "access_codes",
        "("
        "mode = 'shared_wallet' AND allocated_credits = 0 "
        "AND remaining_credits = 0"
        ") OR ("
        "mode = 'prepaid' AND allocated_credits >= 0 "
        "AND remaining_credits >= 0 AND used_credits >= 0 "
        "AND allocated_credits = remaining_credits + used_credits"
        ")",
    )
    op.create_check_constraint(
        "ck_access_codes_credits_nonnegative",
        "access_codes",
        "allocated_credits >= 0 AND remaining_credits >= 0 "
        "AND used_credits >= 0",
    )

    op.drop_constraint(
        "fk_access_codes_redeemed_by_player",
        "access_codes",
        type_="foreignkey",
    )
    op.drop_column("access_codes", "redeemed_at")
    op.drop_column("access_codes", "redeemed_by_player_id")
    op.drop_column("access_codes", "voucher_tokens")
