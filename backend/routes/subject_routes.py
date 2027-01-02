import json
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional, Any
from ..database import get_db
from ..auth import get_current_student

router = APIRouter(prefix="/api", tags=["Subjects & Topics"])

class SubjectCreate(BaseModel):
    name: str
    code: Optional[str] = ""
    color: Optional[str] = "#2563eb"
    description: Optional[str] = ""
    attachments: Optional[Any] = []

class SubjectAttachmentsUpdate(BaseModel):
    attachments: Any

class TopicCreate(BaseModel):
    subject_id: int
    title: str
    difficulty: Optional[str] = "Medium"
    notes: Optional[str] = ""
    attachments: Optional[Any] = []

class TopicAttachmentsUpdate(BaseModel):
    attachments: Any

@router.get("/subjects")
def list_subjects(current_student: dict = Depends(get_current_student)):
    conn = get_db()
    cursor = conn.cursor()
    sid, wid = current_student["id"], current_student["workspace_id"]
    cursor.execute("""
    SELECT s.*, COUNT(t.id) as topic_count
    FROM subjects s
    LEFT JOIN topics t ON s.id = t.subject_id AND t.student_id = ? AND t.workspace_id = ?
    WHERE s.student_id = ? AND s.workspace_id = ?
    GROUP BY s.id
    ORDER BY s.name ASC
    """, (sid, wid, sid, wid))
    rows = cursor.fetchall()
    conn.close()

    parsed_subjects = []
    for r in rows:
        d = dict(r)
        raw_att = d.get("attachments")
        if raw_att:
            try:
                d["attachments"] = json.loads(raw_att) if isinstance(raw_att, str) else raw_att
            except Exception:
                d["attachments"] = []
        else:
            d["attachments"] = []
        parsed_subjects.append(d)

    return {"status": "success", "subjects": parsed_subjects}

@router.post("/subjects")
def create_subject(req: SubjectCreate, current_student: dict = Depends(get_current_student)):
    if not req.name.strip():
        raise HTTPException(status_code=400, detail="Subject name cannot be empty.")

    conn = get_db()
    cursor = conn.cursor()
    sid, wid = current_student["id"], current_student["workspace_id"]
    att_str = json.dumps(req.attachments) if isinstance(req.attachments, list) else (req.attachments or "[]")
    cursor.execute("""
    INSERT INTO subjects (student_id, workspace_id, name, code, color, description, attachments)
    VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (sid, wid, req.name.strip(), req.code.strip(), req.color, req.description.strip(), att_str))
    subject_id = cursor.lastrowid
    conn.commit()
    conn.close()

    return {"status": "success", "message": "Subject created successfully.", "id": subject_id, "workspace_id": wid}

@router.put("/subjects/{subject_id}/attachments")
def update_subject_attachments(subject_id: int, req: SubjectAttachmentsUpdate, current_student: dict = Depends(get_current_student)):
    conn = get_db()
    cursor = conn.cursor()
    sid, wid = current_student["id"], current_student["workspace_id"]
    cursor.execute("SELECT id FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?", (subject_id, sid, wid))
    if not cursor.fetchone():
        conn.close()
        raise HTTPException(status_code=404, detail="Subject not found.")

    att_str = json.dumps(req.attachments) if isinstance(req.attachments, list) else str(req.attachments)
    cursor.execute("UPDATE subjects SET attachments = ? WHERE id = ? AND student_id = ? AND workspace_id = ?", (att_str, subject_id, sid, wid))
    conn.commit()
    conn.close()
    return {"status": "success", "message": "Subject attachments updated successfully."}

@router.delete("/subjects/{subject_id}")
def delete_subject(subject_id: int, current_student: dict = Depends(get_current_student)):
    conn = get_db()
    cursor = conn.cursor()
    sid, wid = current_student["id"], current_student["workspace_id"]
    cursor.execute("DELETE FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?", (subject_id, sid, wid))
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    if deleted == 0:
        raise HTTPException(status_code=404, detail="Subject not found.")
    return {"status": "success", "message": "Subject deleted successfully."}

@router.get("/subjects/{subject_id}/chapters")
def list_subject_chapters(subject_id: int, current_student: dict = Depends(get_current_student)):
    """Return all chapters/units (topics) belonging strictly to the selected subject in the user's workspace."""
    conn = get_db()
    cursor = conn.cursor()
    sid, wid = current_student["id"], current_student["workspace_id"]
    cursor.execute(
        "SELECT id, name FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?",
        (subject_id, sid, wid),
    )
    subject = cursor.fetchone()
    if not subject:
        conn.close()
        raise HTTPException(status_code=404, detail="Selected subject not found in your workspace.")

    cursor.execute(
        """
        SELECT id, subject_id, title, difficulty, notes
        FROM topics
        WHERE subject_id = ? AND student_id = ? AND workspace_id = ?
        ORDER BY title ASC, id ASC
        """,
        (subject_id, sid, wid),
    )
    chapters = [
        {
            "id": r["id"],
            "subject_id": r["subject_id"],
            "title": r["title"],
            "difficulty": r["difficulty"] or "Medium",
            "has_notes": bool((r["notes"] or "").strip()),
        }
        for r in cursor.fetchall()
    ]
    conn.close()

    return {
        "status": "success",
        "subject_id": subject_id,
        "subject_name": subject["name"],
        "chapters": chapters,
    }

@router.get("/topics")
def list_topics(subject_id: Optional[int] = None, current_student: dict = Depends(get_current_student)):
    conn = get_db()
    cursor = conn.cursor()
    sid, wid = current_student["id"], current_student["workspace_id"]
    if subject_id:
        cursor.execute("""
        SELECT t.*, s.name as subject_name, s.color as subject_color
        FROM topics t
        JOIN subjects s ON t.subject_id = s.id AND s.student_id = ? AND s.workspace_id = ?
        WHERE t.student_id = ? AND t.workspace_id = ? AND t.subject_id = ?
        ORDER BY t.title ASC
        """, (sid, wid, sid, wid, subject_id))
    else:
        cursor.execute("""
        SELECT t.*, s.name as subject_name, s.color as subject_color
        FROM topics t
        JOIN subjects s ON t.subject_id = s.id AND s.student_id = ? AND s.workspace_id = ?
        WHERE t.student_id = ? AND t.workspace_id = ?
        ORDER BY s.name ASC, t.title ASC
        """, (sid, wid, sid, wid))
    rows = cursor.fetchall()
    conn.close()
    parsed_topics = []
    for r in rows:
        d = dict(r)
        if isinstance(d.get("attachments"), str):
            try:
                d["attachments"] = json.loads(d["attachments"])
            except Exception:
                d["attachments"] = []
        elif not d.get("attachments"):
            d["attachments"] = []
        parsed_topics.append(d)
    return {"status": "success", "topics": parsed_topics}

@router.post("/topics")
def create_topic(req: TopicCreate, current_student: dict = Depends(get_current_student)):
    if not req.title.strip():
        raise HTTPException(status_code=400, detail="Topic title cannot be empty.")

    conn = get_db()
    cursor = conn.cursor()
    sid, wid = current_student["id"], current_student["workspace_id"]
    # Verify subject belongs to student's workspace
    cursor.execute("SELECT id FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?", (req.subject_id, sid, wid))
    if not cursor.fetchone():
        conn.close()
        raise HTTPException(status_code=404, detail="Subject not found.")

    diff = req.difficulty if req.difficulty in ["Easy", "Medium", "Hard"] else "Medium"
    att_str = json.dumps(req.attachments) if isinstance(req.attachments, list) else (req.attachments or "[]")
    cursor.execute("""
    INSERT INTO topics (student_id, workspace_id, subject_id, title, difficulty, notes, attachments)
    VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (sid, wid, req.subject_id, req.title.strip(), diff, req.notes.strip(), att_str))
    topic_id = cursor.lastrowid
    conn.commit()
    conn.close()

    return {"status": "success", "message": "Topic created successfully.", "id": topic_id, "workspace_id": wid}

@router.put("/topics/{topic_id}/attachments")
def update_topic_attachments(topic_id: int, req: TopicAttachmentsUpdate, current_student: dict = Depends(get_current_student)):
    conn = get_db()
    cursor = conn.cursor()
    sid, wid = current_student["id"], current_student["workspace_id"]
    cursor.execute("SELECT id FROM topics WHERE id = ? AND student_id = ? AND workspace_id = ?", (topic_id, sid, wid))
    if not cursor.fetchone():
        conn.close()
        raise HTTPException(status_code=404, detail="Topic not found.")

    att_str = json.dumps(req.attachments) if isinstance(req.attachments, list) else (req.attachments or "[]")
    cursor.execute("UPDATE topics SET attachments = ? WHERE id = ? AND student_id = ? AND workspace_id = ?", (att_str, topic_id, sid, wid))
    conn.commit()
    conn.close()
    return {"status": "success", "message": "Attachments updated successfully."}

@router.delete("/topics/{topic_id}")
def delete_topic(topic_id: int, current_student: dict = Depends(get_current_student)):
    conn = get_db()
    cursor = conn.cursor()
    sid, wid = current_student["id"], current_student["workspace_id"]
    cursor.execute("DELETE FROM topics WHERE id = ? AND student_id = ? AND workspace_id = ?", (topic_id, sid, wid))
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    if deleted == 0:
        raise HTTPException(status_code=404, detail="Topic not found.")
    return {"status": "success", "message": "Topic deleted successfully."}
