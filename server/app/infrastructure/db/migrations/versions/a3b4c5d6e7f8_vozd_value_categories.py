"""vozd: справочник категорий тематических интересов/ценностей и реестр лемм к ним, профиль пользователя по категориям

Фиксированный перечень категорий — рабочая гипотеза (пополняется редактором, см. POST /vozd/values/categories),
начальный список задан оператором проекта.

Revision ID: a3b4c5d6e7f8
Revises: f2a3b4c5d6e7
Create Date: 2026-12-06
"""
from alembic import op
import sqlalchemy as sa

revision = "a3b4c5d6e7f8"
down_revision = "f2a3b4c5d6e7"
branch_labels = None
depends_on = None

_CATEGORIES = [
        {"name": "безопасность"},
        {"name": "болезни"},
        {"name": "валюта"},
        {"name": "власть"},
        {"name": "война"},
        {"name": "воля"},
        {"name": "гармония"},
        {"name": "гордость"},
        {"name": "государство"},
        {"name": "доверие"},
        {"name": "договор"},
        {"name": "долг"},
        {"name": "единство"},
        {"name": "жизнь"},
        {"name": "закон"},
        {"name": "здоровье"},
        {"name": "идентичность"},
        {"name": "идеология"},
        {"name": "идея"},
        {"name": "институция"},
        {"name": "интерес"},
        {"name": "информация"},
        {"name": "инфраструктура"},
        {"name": "история"},
        {"name": "кибертехнологии"},
        {"name": "климат"},
        {"name": "контроль"},
        {"name": "конфликт"},
        {"name": "культура"},
        {"name": "личность"},
        {"name": "материальные блага"},
        {"name": "материальный урон"},
        {"name": "материальный ущерб"},
        {"name": "мир"},
        {"name": "наука"},
        {"name": "нация"},
        {"name": "образование"},
        {"name": "опасность"},
        {"name": "опыт"},
        {"name": "победа"},
        {"name": "подвиг"},
        {"name": "права"},
        {"name": "преступление"},
        {"name": "принуждение"},
        {"name": "природа"},
        {"name": "продвижение"},
        {"name": "развитие"},
        {"name": "регион"},
        {"name": "религия"},
        {"name": "ресурсы"},
        {"name": "риск"},
        {"name": "родина"},
        {"name": "самость"},
        {"name": "свобода"},
        {"name": "семья"},
        {"name": "система"},
        {"name": "смерть"},
        {"name": "совесть"},
        {"name": "справедливость"},
        {"name": "стабильность"},
        {"name": "стремление к успеху"},
        {"name": "суверенитет"},
        {"name": "терроризм"},
        {"name": "технологии"},
        {"name": "традиция"},
        {"name": "человечность"},
        {"name": "честь"},
        {"name": "экстремизм"},
        {"name": "энергетика"},
        {"name": "эстетика"},
        {"name": "ядерное оружие"},
        {"name": "ясность"},
]


def upgrade() -> None:
    op.create_table(
        "vozd_value_categories",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_unique_constraint("uq_vozd_value_categories_name", "vozd_value_categories", ["name"])

    categories_table = sa.table("vozd_value_categories", sa.column("name", sa.String))
    op.bulk_insert(categories_table, _CATEGORIES)

    op.create_table(
        "vozd_value_lemmas",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "category_id", sa.Integer(), sa.ForeignKey("vozd_value_categories.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("lemma", sa.String(255), nullable=False),
        sa.Column("source", sa.String(16), nullable=False, server_default="operator"),  # operator | llm
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_vozd_value_lemmas_category_id", "vozd_value_lemmas", ["category_id"])
    op.create_index("ix_vozd_value_lemmas_lemma", "vozd_value_lemmas", ["lemma"])
    op.create_unique_constraint("uq_vozd_value_lemmas", "vozd_value_lemmas", ["category_id", "lemma"])

    op.create_table(
        "vozd_user_values",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("vozd_users.id", ondelete="CASCADE"), nullable=False),
        # 0 — по всем данным пользователя; иначе id социальной группы (как у vozd_user_profiles.group_key)
        sa.Column("group_key", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("scores", sa.JSON(), nullable=True),
        sa.Column("data", sa.JSON(), nullable=True),
        sa.Column("signature", sa.String(64), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_vozd_user_values_user_id", "vozd_user_values", ["user_id"])
    op.create_unique_constraint("uq_vozd_user_values", "vozd_user_values", ["user_id", "group_key"])


def downgrade() -> None:
    op.drop_table("vozd_user_values")
    op.drop_table("vozd_value_lemmas")
    op.drop_table("vozd_value_categories")
