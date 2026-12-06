"""vozd: группы по темпераменту/психотипу/потребностям, верификация участников группы, роли пользователей

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
Create Date: 2026-12-06
"""
from alembic import op
import sqlalchemy as sa

revision = "f2a3b4c5d6e7"
down_revision = "e1f2a3b4c5d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # отдельный (от основного LLM-профиля) расчёт: распределение пользователя по кодам
    # 601–604 / 701–708 / 801–810 через простые правила-пороги (см. use_case/vozd/groups_classification.py)
    op.add_column("vozd_user_profiles", sa.Column("groups_status", sa.String(32), nullable=True))
    op.add_column("vozd_user_profiles", sa.Column("groups_profile", sa.JSON(), nullable=True))
    op.add_column("vozd_user_profiles", sa.Column("groups_data", sa.JSON(), nullable=True))
    op.add_column("vozd_user_profiles", sa.Column("groups_llm", sa.JSON(), nullable=True))
    op.add_column("vozd_user_profiles", sa.Column("groups_signature", sa.String(64), nullable=True))
    op.add_column("vozd_user_profiles", sa.Column("groups_computed_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "vozd_group_verified_users",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("group_id", sa.Integer(), sa.ForeignKey("social_groups.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("external_id", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_vozd_group_verified_users_group_id", "vozd_group_verified_users", ["group_id"])
    op.create_unique_constraint(
        "uq_vozd_group_verified_users", "vozd_group_verified_users", ["group_id", "platform", "external_id"]
    )

    op.create_table(
        "vozd_user_roles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("vozd_users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("group_id", sa.Integer(), sa.ForeignKey("social_groups.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_code", sa.Integer(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("reasoning", sa.Text(), nullable=True),
        sa.Column("data", sa.JSON(), nullable=True),
        sa.Column("llm", sa.JSON(), nullable=True),
        sa.Column("signature", sa.String(64), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_vozd_user_roles_user_id", "vozd_user_roles", ["user_id"])
    op.create_index("ix_vozd_user_roles_group_id", "vozd_user_roles", ["group_id"])
    op.create_unique_constraint("uq_vozd_user_roles", "vozd_user_roles", ["user_id", "group_id"])


def downgrade() -> None:
    op.drop_table("vozd_user_roles")
    op.drop_table("vozd_group_verified_users")
    op.drop_column("vozd_user_profiles", "groups_computed_at")
    op.drop_column("vozd_user_profiles", "groups_signature")
    op.drop_column("vozd_user_profiles", "groups_llm")
    op.drop_column("vozd_user_profiles", "groups_data")
    op.drop_column("vozd_user_profiles", "groups_profile")
    op.drop_column("vozd_user_profiles", "groups_status")
