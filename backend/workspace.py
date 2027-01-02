"""
Multi-Tenant Workspace Helper
=============================
Guarantees every student (local, Google OAuth, or demo) has exactly one
persistent, isolated workspace associated with their unique student_id.
"""

import uuid
from typing import Optional

TENANT_TABLES = (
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
    "audio_revisions",
    "audio_bookmarks",
    "audio_playback_history",
)


def _format_workspace_name(name: str, email: str) -> str:
    clean = (name or "").strip()
    if not clean and email:
        clean = email.split("@", 1)[0].strip()
    if not clean:
        clean = "Student"
    return f"{clean}'s Workspace"


def ensure_student_workspace(
    cursor,
    student_id: int,
    name: str = "",
    email: str = "",
    is_demo: Optional[bool] = None,
) -> dict:
    """Retrieve the student's unique workspace or create one safely."""
    cursor.execute(
        "SELECT id, workspace_uid, owner_student_id, name, is_demo FROM workspaces WHERE owner_student_id = ?",
        (student_id,),
    )
    row = cursor.fetchone()
    if row:
        ws = dict(row)
        ws["is_demo"] = bool(ws.get("is_demo"))
        return ws

    if is_demo is None:
        is_demo = (email or "").lower().strip() == "alex.student@example.com"

    ws_uid = f"ws_{uuid.uuid4().hex}"
    ws_name = _format_workspace_name(name, email)
    cursor.execute(
        """
        INSERT INTO workspaces (workspace_uid, owner_student_id, name, is_demo)
        VALUES (?, ?, ?, ?)
        """,
        (ws_uid, student_id, ws_name, 1 if is_demo else 0),
    )
    ws_id = cursor.lastrowid

    # Non-destructively assign any existing pre-migration rows owned by this student
    for tbl in TENANT_TABLES:
        try:
            cursor.execute(
                f"UPDATE {tbl} SET workspace_id = ? WHERE student_id = ? AND workspace_id IS NULL",
                (ws_id, student_id),
            )
        except Exception:
            pass

    return {
        "id": ws_id,
        "workspace_uid": ws_uid,
        "owner_student_id": student_id,
        "name": ws_name,
        "is_demo": bool(is_demo),
    }


def get_workspace_id(student: dict) -> int:
    """Extract authenticated workspace_id strictly from server-resolved student context."""
    wid = student.get("workspace_id")
    if wid is None:
        raise ValueError("Authenticated workspace context is missing.")
    return int(wid)
