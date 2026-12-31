"""add file_hash column to documents for duplicate upload prevention

Revision ID: 0002_add_document_file_hash
Revises: 0001_initial_schema
Create Date: 2026-12-31
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision: str = "0002_add_document_file_hash"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in inspect(bind).get_columns("documents")}
    if "file_hash" not in cols:
        op.add_column("documents", sa.Column("file_hash", sa.String(length=64), nullable=False, server_default=""))
        op.create_index("idx_documents_file_hash", "documents", ["student_id", "file_hash"])


def downgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in inspect(bind).get_columns("documents")}
    if "file_hash" in cols:
        try:
            op.drop_index("idx_documents_file_hash", table_name="documents")
        except Exception:
            pass
        op.drop_column("documents", "file_hash")
