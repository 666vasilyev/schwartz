"""хранилище файлов проектов wall / vozd

Revision ID: e9b1c3d5f7a2
Revises: d6e7f8a9b0c1
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa

revision = "e9b1c3d5f7a2"
down_revision = "d6e7f8a9b0c1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stored_files",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project", sa.String(16), nullable=False),
        sa.Column("original_name", sa.String(255), nullable=False),
        sa.Column("stored_name", sa.String(64), nullable=False),
        sa.Column("content_type", sa.String(255), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("uploaded_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("stored_name", name="uq_stored_files_stored_name"),
    )
    op.create_index("ix_stored_files_project", "stored_files", ["project"])
    op.create_index("ix_stored_files_created_at", "stored_files", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_stored_files_created_at", table_name="stored_files")
    op.drop_index("ix_stored_files_project", table_name="stored_files")
    op.drop_table("stored_files")
