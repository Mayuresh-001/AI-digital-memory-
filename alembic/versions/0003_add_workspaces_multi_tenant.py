"""add multi-tenant workspaces table and workspace_id ownership across tenant tables

Revision ID: 0003_add_workspaces_multi_tenant
Revises: 0002_add_document_file_hash
Create Date: 2027-01-01
"""
from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect, text

revision: str = "0003_add_workspaces_multi_tenant"
down_revision: Union[str, None] = "0002_add_document_file_hash"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_TABLES = [
    "subjects",
    "topics",
    "study_sessions",
    "quiz_attempts",
    "revisions",
    "documents",
    "document_processing",
    "memories",
    "memory_chunks",
    "memory_embeddings",
    "memory_tags",
    "memory_sources",
]


def upgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    existing_tables = set(insp.get_table_names())

    # 1. Create workspaces table safely (never drops/resets any existing table or data)
    if "workspaces" not in existing_tables:
        op.create_table(
            "workspaces",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("workspace_uid", sa.String(length=64), nullable=False, unique=True),
            sa.Column(
                "owner_student_id",
                sa.Integer(),
                sa.ForeignKey("students.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("is_demo", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
            mysql_engine="InnoDB",
            mysql_charset="utf8mb4",
        )
        op.create_index("ix_workspaces_workspace_uid", "workspaces", ["workspace_uid"], unique=True)
        op.create_index("idx_workspaces_owner", "workspaces", ["owner_student_id"])

    # 2. Add nullable workspace_id column + index to every tenant-owned table (additive, preserves rows)
    for tbl in TENANT_TABLES:
        if tbl not in existing_tables:
            continue
        cols = {c["name"] for c in insp.get_columns(tbl)}
        if "workspace_id" not in cols:
            op.add_column(tbl, sa.Column("workspace_id", sa.Integer(), nullable=True))
            op.create_index(f"ix_{tbl}_workspace_id", tbl, ["workspace_id"])

    # 3. Provision a unique workspace for every existing student and backfill all existing rows
    students = bind.execute(text("SELECT id, name, email FROM students ORDER BY id ASC")).fetchall()
    for st_id, st_name, st_email in students:
        existing_ws = bind.execute(
            text("SELECT id FROM workspaces WHERE owner_student_id = :sid"),
            {"sid": st_id},
        ).fetchone()
        if existing_ws:
            ws_id = existing_ws[0]
        else:
            is_demo = 1 if (st_email or "").lower().strip() == "alex.student@example.com" else 0
            clean_name = (st_name or "").strip() or ((st_email or "Student").split("@")[0])
            ws_uid = f"ws_{uuid.uuid4().hex}"
            bind.execute(
                text(
                    "INSERT INTO workspaces (workspace_uid, owner_student_id, name, is_demo) "
                    "VALUES (:uid, :sid, :wname, :demo)"
                ),
                {"uid": ws_uid, "sid": st_id, "wname": f"{clean_name}'s Workspace", "demo": is_demo},
            )
            ws_id = bind.execute(
                text("SELECT id FROM workspaces WHERE owner_student_id = :sid"),
                {"sid": st_id},
            ).scalar()

        for tbl in TENANT_TABLES:
            if tbl not in existing_tables:
                continue
            bind.execute(
                text(f"UPDATE {tbl} SET workspace_id = :wid WHERE student_id = :sid AND workspace_id IS NULL"),
                {"wid": ws_id, "sid": st_id},
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    existing_tables = set(insp.get_table_names())
    for tbl in TENANT_TABLES:
        if tbl not in existing_tables:
            continue
        cols = {c["name"] for c in insp.get_columns(tbl)}
        if "workspace_id" in cols:
            try:
                op.drop_index(f"ix_{tbl}_workspace_id", table_name=tbl)
            except Exception:
                pass
            op.drop_column(tbl, "workspace_id")
    if "workspaces" in existing_tables:
        op.drop_table("workspaces")
