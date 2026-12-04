"""add embedding_cache for semantic search vectors

Revision ID: f1c6d8a3e5b7
Revises: e3a9c7d2b4f1
Create Date: 2026-12-04 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f1c6d8a3e5b7"
down_revision: Union[str, None] = "e3a9c7d2b4f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "embedding_cache",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("model", sa.String(length=160), nullable=False),
        sa.Column("text_hash", sa.String(length=64), nullable=False),
        sa.Column("vector_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("model", "text_hash", name="uq_embedding_cache_model_text"),
    )


def downgrade() -> None:
    op.drop_table("embedding_cache")
