"""журнал мер реагирования (ответные действия по подборке новостей)

Revision ID: f8a9b0c1d2e3
Revises: e9b1c3d5f7a2
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa

revision = "f8a9b0c1d2e3"
down_revision = "e9b1c3d5f7a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "response_action_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("scenario", sa.String(16), nullable=False),
        sa.Column("post_ids", sa.JSON(), nullable=False),
        sa.Column("primary_post_id", sa.BigInteger(), nullable=True),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("sources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("audience", sa.String(32), nullable=True),
        sa.Column("channel", sa.String(32), nullable=True),
        sa.Column("tone", sa.String(32), nullable=True),
        sa.Column("direction", sa.String(64), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("prompt_name", sa.String(128), nullable=False),
        sa.Column("provider", sa.String(64), nullable=True),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="generated"),
        sa.Column("dispatch_log_ids", sa.JSON(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_response_action_logs_created_at", "response_action_logs", ["created_at"])
    op.create_index("ix_response_action_logs_action", "response_action_logs", ["action"])
    op.create_index("ix_response_action_logs_scenario", "response_action_logs", ["scenario"])
    op.create_index("ix_response_action_logs_source_id", "response_action_logs", ["source_id"])
    op.create_index("ix_response_action_logs_status", "response_action_logs", ["status"])


def downgrade() -> None:
    for name in ("status", "source_id", "scenario", "action", "created_at"):
        op.drop_index(f"ix_response_action_logs_{name}", table_name="response_action_logs")
    op.drop_table("response_action_logs")
