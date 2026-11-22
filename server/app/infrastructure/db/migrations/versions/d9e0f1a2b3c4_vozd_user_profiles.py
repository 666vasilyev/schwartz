"""vozd: профили пользователей (профилирование через LLM)

Revision ID: d9e0f1a2b3c4
Revises: c8d9e0f1a2b3
Create Date: 2026-11-22
"""
from alembic import op
import sqlalchemy as sa

revision = "d9e0f1a2b3c4"
down_revision = "c8d9e0f1a2b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "vozd_user_profiles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("vozd_users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("group_key", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(32), nullable=False, server_default="computed"),
        sa.Column("profile", sa.JSON(), nullable=True),
        sa.Column("data", sa.JSON(), nullable=True),
        sa.Column("llm", sa.JSON(), nullable=True),
        sa.Column("signature", sa.String(64), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "group_key", name="uq_vozd_user_profiles"),
    )
    op.create_index("ix_vozd_user_profiles_user_id", "vozd_user_profiles", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_vozd_user_profiles_user_id", table_name="vozd_user_profiles")
    op.drop_table("vozd_user_profiles")
