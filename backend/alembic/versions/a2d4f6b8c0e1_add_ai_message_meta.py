"""add ai_messages.meta_json for agent details

Revision ID: a2d4f6b8c0e1
Revises: f1c6d8a3e5b7
Create Date: 2026-12-04 00:00:01.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a2d4f6b8c0e1"
down_revision: Union[str, None] = "f1c6d8a3e5b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("ai_messages") as batch:
        batch.add_column(sa.Column("meta_json", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("ai_messages") as batch:
        batch.drop_column("meta_json")
