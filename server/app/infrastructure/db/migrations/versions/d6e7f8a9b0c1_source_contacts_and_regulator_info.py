"""контакты источников и данные регуляторов групп источников

Revision ID: d6e7f8a9b0c1
Revises: c5d6e7f8a9b0
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa

revision = "d6e7f8a9b0c1"
down_revision = "c5d6e7f8a9b0"
branch_labels = None
depends_on = None

_SOURCE_COLUMNS = [
    ("contact_phone", sa.String(64)),
    ("contact_person", sa.String(255)),
    ("contact_address", sa.String(512)),
    ("legal_entity", sa.String(255)),
    ("complaint_url", sa.String(512)),
    ("contact_notes", sa.Text()),
]
_CATEGORY_COLUMNS = [
    ("regulator_name", sa.String(255)),
    ("regulator_contact_person", sa.String(255)),
    ("regulator_phone", sa.String(64)),
    ("regulator_address", sa.String(512)),
    ("regulator_website", sa.String(512)),
    ("regulator_notes", sa.Text()),
]


def upgrade() -> None:
    for name, type_ in _SOURCE_COLUMNS:
        op.add_column("sources", sa.Column(name, type_, nullable=True))
    for name, type_ in _CATEGORY_COLUMNS:
        op.add_column("source_categories", sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    for name, _ in reversed(_CATEGORY_COLUMNS):
        op.drop_column("source_categories", name)
    for name, _ in reversed(_SOURCE_COLUMNS):
        op.drop_column("sources", name)
