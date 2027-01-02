"""Add audio_segments table for chapter-wise AI Notes to Audio conversion."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0005_add_audio_segments"
down_revision = "0004_add_audio_revision_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "audio_segments" in inspector.get_table_names():
        return

    large_text = sa.Text().with_variant(mysql.LONGTEXT(), "mysql")
    op.create_table(
        "audio_segments",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("audio_id", sa.Integer(), sa.ForeignKey("audio_revisions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("student_id", sa.Integer(), sa.ForeignKey("students.id", ondelete="CASCADE"), nullable=False),
        sa.Column("workspace_id", sa.Integer(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True),
        sa.Column("segment_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("section_title", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("script_text", large_text, nullable=False),
        sa.Column("audio_path", sa.Text(), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("tts_provider", sa.String(length=48), nullable=False, server_default="browser-tts"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="completed"),
        sa.Column("error_message", sa.Text(), nullable=False),
        sa.Column("last_position_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )
    op.create_index("idx_audio_seg_owner", "audio_segments", ["audio_id", "student_id", "workspace_id", "segment_index"])
    op.create_index("ix_audio_segments_workspace_id", "audio_segments", ["workspace_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "audio_segments" in inspector.get_table_names():
        op.drop_table("audio_segments")
