"""Add Shared Wallet membership limits and account enrollments.

Revision ID: f3a8c2d91b70
Revises: d7c91e4a62b8

NULL max_members means unlimited membership. Existing access codes remain
unlimited and retain their existing activation behavior until the
Shared Wallet enrollment logic is deployed.
"""

from alembic import op
import sqlalchemy as sa


revision = "f3a8c2d91b70"
down_revision = "d7c91e4a62b8"
branch_labels = None
depends_on = None


def upgrade():
    # Existing codes receive NULL, which means no membership limit.
    op.add_column(
        "access_codes",
        sa.Column("max_members", sa.Integer(), nullable=True),
    )

    op.create_check_constraint(
        "ck_access_codes_max_members_positive",
        "access_codes",
        "max_members IS NULL OR max_members > 0",
    )

    op.create_check_constraint(
        "ck_access_codes_member_limit_shared_only",
        "access_codes",
        "mode = 'shared_wallet' OR max_members IS NULL",
    )

    # One account can enroll only once per Shared Wallet code.
    # CASCADE removes enrollment history only if the code or account itself
    # is permanently deleted; ordinary revocation does not delete records.
    op.create_table(
        "access_code_enrollments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("access_code_id", sa.String(length=36), nullable=False),
        sa.Column("player_id", sa.String(length=36), nullable=False),
        sa.Column(
            "enrolled_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.Column(
            "last_used_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(
            ["access_code_id"],
            ["access_codes.id"],
            name="fk_access_code_enrollments_access_code_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["player_id"],
            ["player_accounts.id"],
            name="fk_access_code_enrollments_player_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "access_code_id",
            "player_id",
            name="uq_access_code_enrollments_code_player",
        ),
    )

    op.create_index(
        "ix_access_code_enrollments_code",
        "access_code_enrollments",
        ["access_code_id"],
    )

    op.create_index(
        "ix_access_code_enrollments_player",
        "access_code_enrollments",
        ["player_id"],
    )


def downgrade():
    # Enrollment history is valuable audit data. Refuse to discard it
    # automatically if any account has enrolled in a Shared Wallet code.
    connection = op.get_bind()
    enrollment_count = connection.execute(
        sa.text("SELECT COUNT(*) FROM access_code_enrollments")
    ).scalar_one()

    if enrollment_count:
        raise RuntimeError(
            "Cannot downgrade while Shared Wallet enrollment records exist. "
            "Preserve or explicitly resolve this history before downgrading."
        )

    op.drop_index(
        "ix_access_code_enrollments_player",
        table_name="access_code_enrollments",
    )
    op.drop_index(
        "ix_access_code_enrollments_code",
        table_name="access_code_enrollments",
    )
    op.drop_table("access_code_enrollments")

    op.drop_constraint(
        "ck_access_codes_member_limit_shared_only",
        "access_codes",
        type_="check",
    )
    op.drop_constraint(
        "ck_access_codes_max_members_positive",
        "access_codes",
        type_="check",
    )
    op.drop_column("access_codes", "max_members")
