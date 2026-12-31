"""initial schema with students, subjects, topics, quizzes, ml, and memory engine tables

Revision ID: 0001_initial_schema
Revises: 
Create Date: 2026-12-31
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

from backend.models import Base

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    # Creates all ORM tables safely (idempotent across fresh MySQL & existing SQLite databases)
    Base.metadata.create_all(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind, checkfirst=True)
