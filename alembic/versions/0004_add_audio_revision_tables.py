"""add audio revision library, bookmarks, and playback history tables

Revision ID: 0004_add_audio_revision_tables
Revises: 0003_add_workspaces_multi_tenant
Create Date: 2027-01-02
"""
from typing import Sequence, Union

from alembic import op
from backend.models import AudioBookmark, AudioPlaybackHistory, AudioRevision

revision: str = "0004_add_audio_revision_tables"
down_revision: Union[str, None] = "0003_add_workspaces_multi_tenant"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    for tbl in (AudioRevision.__table__, AudioBookmark.__table__, AudioPlaybackHistory.__table__):
        tbl.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    for tbl in (AudioPlaybackHistory.__table__, AudioBookmark.__table__, AudioRevision.__table__):
        tbl.drop(bind=bind, checkfirst=True)
