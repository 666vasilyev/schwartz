"""жалобы и отчёты: почтовые адреса источников/категорий и журнал отправки

Revision ID: e1f2a3b4c5d6
Revises: d9e0f1a2b3c4
Create Date: 2026-12-06
"""
from alembic import op
import sqlalchemy as sa

revision = "e1f2a3b4c5d6"
down_revision = "d9e0f1a2b3c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("moderation_email", sa.String(255), nullable=True))
    op.add_column("sources", sa.Column("local_authority_email", sa.String(255), nullable=True))
    op.add_column("source_categories", sa.Column("decision_center_email", sa.String(255), nullable=True))

    op.create_table(
        "report_dispatch_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("threat_type", sa.String(16), nullable=False),
        sa.Column("threat_id", sa.BigInteger(), nullable=False),
        sa.Column("direction", sa.String(64), nullable=True),
        sa.Column("measure", sa.String(32), nullable=False),
        sa.Column("recipient_role", sa.String(32), nullable=False),
        sa.Column("recipient_email", sa.String(255), nullable=False),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("sources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("subject", sa.String(512), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("sent_by_user_id", sa.Integer(), nullable=True),
    )
    op.create_index("ix_report_dispatch_logs_created_at", "report_dispatch_logs", ["created_at"])
    op.create_index("ix_report_dispatch_logs_kind", "report_dispatch_logs", ["kind"])
    op.create_index("ix_report_dispatch_logs_threat", "report_dispatch_logs", ["threat_type", "threat_id"])
    op.create_index("ix_report_dispatch_logs_direction", "report_dispatch_logs", ["direction"])
    op.create_index("ix_report_dispatch_logs_measure", "report_dispatch_logs", ["measure"])
    op.create_index("ix_report_dispatch_logs_recipient_email", "report_dispatch_logs", ["recipient_email"])
    op.create_index("ix_report_dispatch_logs_source_id", "report_dispatch_logs", ["source_id"])
    op.create_index("ix_report_dispatch_logs_status", "report_dispatch_logs", ["status"])


def downgrade() -> None:
    for name in (
        "status", "source_id", "recipient_email", "measure", "direction", "threat", "kind", "created_at",
    ):
        op.drop_index(f"ix_report_dispatch_logs_{name}", table_name="report_dispatch_logs")
    op.drop_table("report_dispatch_logs")
    op.drop_column("source_categories", "decision_center_email")
    op.drop_column("sources", "local_authority_email")
    op.drop_column("sources", "moderation_email")
