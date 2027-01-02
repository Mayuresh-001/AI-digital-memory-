"""
AI Topic Intelligence & Smart Gist Generator API Routes
=======================================================
Reuses existing auth, workspace isolation, Gemini integration, semantic memory
tables (memories, memory_tags, memory_sources, memory_embeddings), Revision Planner
topics/subjects, Quiz Bank (quiz_questions), and Audio Revision generator.
No extra database migrations are required.
"""

import hashlib
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import get_current_student
from ..database import get_db
from ..memory_engine import generate_summary, index_memory_record
from ..topic_intelligence_service import (
    VALID_FOLLOWUPS,
    VALID_LENGTHS,
    build_audio_script_source,
    generate_followup_action,
    generate_topic_intelligence,
    retrieve_student_sources,
)
from .audio_routes import AudioGenerateRequest, generate_audio_revision

router = APIRouter(prefix="/api/topic-intelligence", tags=["AI Topic Intelligence"])


class GenerateTopicRequest(BaseModel):
    query: str
    subject_id: Optional[int] = None
    length: Optional[str] = "medium"  # short | medium | detailed


class FollowUpRequest(BaseModel):
    action: str  # simpler | example | diagram | questions | mcqs | flashcards | exam_answer
    topic_title: str
    topic_context: str
    sources: Optional[List[Dict[str, Any]]] = []


class SaveMemoryRequest(BaseModel):
    title: str
    content: str
    memory_type: Optional[str] = "Concepts"  # Notes | Concepts | Formulas | Important Questions | Personal Study Insights
    subject_id: Optional[int] = None
    topic_id: Optional[int] = None
    tags: Optional[List[str]] = []
    summary: Optional[str] = ""
    source_label: Optional[str] = "AI Topic Intelligence"
    sources: Optional[List[Dict[str, Any]]] = []


class AddToRevisionRequest(BaseModel):
    title: str
    subject_id: Optional[int] = None
    subject_name: Optional[str] = ""
    difficulty: Optional[str] = "Medium"
    notes: Optional[str] = ""


class SaveMcqsRequest(BaseModel):
    topic_title: str
    subject_id: Optional[int] = None
    topic_id: Optional[int] = None
    mcqs: List[Dict[str, Any]]


class GenerateTopicAudioRequest(BaseModel):
    content_mode: Optional[str] = "full_explanation"  # full_explanation | gist | definitions | quick_revision
    language: Optional[str] = "en"  # en | hi
    subject_id: Optional[int] = None
    topic_id: Optional[int] = None
    payload: Dict[str, Any]
    force_regenerate: Optional[bool] = False


def _clean_tags(tags: Optional[List[str]]) -> List[str]:
    out = []
    seen = set()
    for raw in tags or []:
        t = re.sub(r"\s+", " ", str(raw or "")).strip(" ,#")
        if not t or len(t) > 40:
            continue
        low = t.lower()
        if low not in seen:
            seen.add(low)
            out.append(t)
    return out[:10]


def _normalize_text_for_hash(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _find_or_create_subject(cursor, sid: int, wid: int, subject_id: Optional[int], subject_name: str = "") -> int:
    if subject_id:
        cursor.execute(
            "SELECT id FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (subject_id, sid, wid),
        )
        row = cursor.fetchone()
        if row:
            return row["id"]

    target_name = (subject_name or "").strip() or "AI Topic Intelligence"
    cursor.execute(
        "SELECT id FROM subjects WHERE LOWER(name) = LOWER(?) AND student_id = ? AND workspace_id = ? LIMIT 1",
        (target_name, sid, wid),
    )
    row = cursor.fetchone()
    if row:
        return row["id"]

    cursor.execute(
        "INSERT INTO subjects (student_id, workspace_id, name, code, color, description, attachments) VALUES (?, ?, ?, '', '#4f46e5', ?, '[]')",
        (sid, wid, target_name, "Topics added from AI Topic Intelligence"),
    )
    return cursor.lastrowid


@router.get("/subjects")
def get_topic_intel_context(current_student: dict = Depends(get_current_student)):
    """Return workspace-scoped subjects, topics, and source counts for the UI."""
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT id, name, code, color FROM subjects WHERE student_id = ? AND workspace_id = ? ORDER BY name ASC",
        (sid, wid),
    )
    subjects = [dict(r) for r in cursor.fetchall()]

    cursor.execute(
        "SELECT COUNT(*) AS c FROM documents WHERE student_id = ? AND workspace_id = ?",
        (sid, wid),
    )
    doc_count = int((cursor.fetchone() or {"c": 0})["c"] or 0)

    cursor.execute(
        "SELECT COUNT(*) AS c FROM memories WHERE student_id = ? AND workspace_id = ?",
        (sid, wid),
    )
    memory_count = int((cursor.fetchone() or {"c": 0})["c"] or 0)

    cursor.execute(
        "SELECT COUNT(*) AS c FROM topics WHERE student_id = ? AND workspace_id = ?",
        (sid, wid),
    )
    topic_count = int((cursor.fetchone() or {"c": 0})["c"] or 0)

    conn.close()
    return {
        "status": "success",
        "gemini_configured": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        "subjects": subjects,
        "knowledge_counts": {
            "documents": doc_count,
            "memories": memory_count,
            "topics": topic_count,
        },
    }


@router.post("/generate")
def generate_topic_guide(req: GenerateTopicRequest, current_student: dict = Depends(get_current_student)):
    query = (req.query or "").strip()
    if len(query) < 3:
        raise HTTPException(status_code=400, detail="Please enter a topic, concept, or question (at least 3 characters).")
    length = (req.length or "medium").strip().lower()
    if length not in VALID_LENGTHS:
        length = "medium"

    sid, wid = current_student["id"], current_student["workspace_id"]

    conn = get_db()
    cursor = conn.cursor()
    # Validate explicit subject ownership
    subject_id = req.subject_id
    if subject_id:
        cursor.execute(
            "SELECT id FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (subject_id, sid, wid),
        )
        if not cursor.fetchone():
            conn.close()
            raise HTTPException(status_code=404, detail="Selected subject not found in your workspace.")

    retrieval = retrieve_student_sources(
        cursor=cursor,
        student_id=sid,
        workspace_id=wid,
        query=query,
        subject_id=subject_id,
        limit=8,
    )
    conn.close()

    result, err = generate_topic_intelligence(
        query=query,
        length=length,
        sources=retrieval["sources"],
        subject_info=retrieval["subject_info"],
        syllabus_topics=retrieval["syllabus_topics"],
    )
    if err or not result:
        status_code = 503 if "GEMINI_API_KEY" in (err or "") else 502
        raise HTTPException(status_code=status_code, detail=err or "AI generation failed.")

    return {"status": "success", "result": result}


@router.post("/followup")
def run_topic_followup(req: FollowUpRequest, current_student: dict = Depends(get_current_student)):
    action = (req.action or "").strip().lower()
    if action not in VALID_FOLLOWUPS:
        raise HTTPException(status_code=400, detail=f"Invalid follow-up action '{req.action}'.")
    if not (req.topic_title or "").strip():
        raise HTTPException(status_code=400, detail="Topic title is required for follow-up actions.")

    result, err = generate_followup_action(
        action=action,
        topic_title=req.topic_title.strip(),
        topic_context=req.topic_context or "",
        sources=(req.sources or [])[:6],
    )
    if err or not result:
        status_code = 503 if "GEMINI_API_KEY" in (err or "") else 502
        raise HTTPException(status_code=status_code, detail=err or "Follow-up generation failed.")

    return {"status": "success", "result": result}


@router.post("/save-memory")
def save_topic_to_memory(req: SaveMemoryRequest, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    title = (req.title or "").strip()[:240]
    content = (req.content or "").strip()
    if not title or not content:
        raise HTTPException(status_code=400, detail="Title and content are required to save to Digital Memory.")

    valid_types = {"Notes", "Concepts", "Formulas", "Important Questions", "Personal Study Insights"}
    m_type = req.memory_type if req.memory_type in valid_types else "Concepts"
    summary = (req.summary or "").strip() or generate_summary(content, max_sentences=2)
    tags = _clean_tags((req.tags or []) + ["Topic Intelligence"])
    study_date = datetime.now().strftime("%Y-%m-%d")

    conn = get_db()
    cursor = conn.cursor()

    # Validate explicit subject/topic ownership
    subject_id = req.subject_id
    topic_id = req.topic_id
    if subject_id:
        cursor.execute(
            "SELECT id FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (subject_id, sid, wid),
        )
        if not cursor.fetchone():
            conn.close()
            raise HTTPException(status_code=404, detail="Selected subject not found.")
    if topic_id:
        cursor.execute(
            "SELECT id, subject_id FROM topics WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (topic_id, sid, wid),
        )
        trow = cursor.fetchone()
        if not trow:
            conn.close()
            raise HTTPException(status_code=404, detail="Selected topic not found.")
        if not subject_id:
            subject_id = trow["subject_id"]

    # Prevent duplicate saved items in the same workspace
    norm_new = hashlib.sha256(_normalize_text_for_hash(f"{title}|{m_type}|{content}").encode("utf-8")).hexdigest()
    cursor.execute(
        "SELECT id, title, content, memory_type, summary, study_date FROM memories WHERE student_id = ? AND workspace_id = ? AND LOWER(title) = LOWER(?) AND memory_type = ?",
        (sid, wid, title, m_type),
    )
    for existing in cursor.fetchall():
        norm_old = hashlib.sha256(_normalize_text_for_hash(f"{existing['title']}|{existing['memory_type']}|{existing['content']}").encode("utf-8")).hexdigest()
        if norm_old == norm_new:
            conn.close()
            return {
                "status": "success",
                "duplicate": True,
                "message": "Already saved in your Digital Memory (duplicate prevented).",
                "memory_id": existing["id"],
            }

    cursor.execute(
        """
        INSERT INTO memories (student_id, workspace_id, subject_id, topic_id, semester, title, content, summary, memory_type, source_type, study_date)
        VALUES (?, ?, ?, ?, '', ?, ?, ?, ?, 'topic_intelligence', ?)
        """,
        (sid, wid, subject_id, topic_id, title, content, summary, m_type, study_date),
    )
    memory_id = cursor.lastrowid

    for tg in tags:
        cursor.execute(
            "SELECT 1 FROM memory_tags WHERE memory_id = ? AND student_id = ? AND LOWER(tag) = LOWER(?)",
            (memory_id, sid, tg),
        )
        if not cursor.fetchone():
            cursor.execute(
                "INSERT INTO memory_tags (student_id, workspace_id, memory_id, tag) VALUES (?, ?, ?, ?)",
                (sid, wid, memory_id, tg),
            )

    # Link student source documents if grounded in uploaded files
    linked_any = False
    for src in (req.sources or [])[:5]:
        if isinstance(src, dict) and src.get("source_type") == "document" and src.get("source_id"):
            cursor.execute(
                "SELECT id FROM documents WHERE id = ? AND student_id = ? AND workspace_id = ?",
                (src["source_id"], sid, wid),
            )
            if cursor.fetchone():
                label = f"{src.get('title') or 'Document'} ({src.get('section_label') or 'Section'})"[:180]
                cursor.execute(
                    "INSERT INTO memory_sources (student_id, workspace_id, memory_id, document_id, source_label, excerpt) VALUES (?, ?, ?, ?, ?, ?)",
                    (sid, wid, memory_id, src["source_id"], label, str(src.get("excerpt") or "")[:220]),
                )
                linked_any = True

    if not linked_any:
        cursor.execute(
            "INSERT INTO memory_sources (student_id, workspace_id, memory_id, source_label, excerpt) VALUES (?, ?, ?, ?, ?)",
            (sid, wid, memory_id, (req.source_label or "AI Topic Intelligence")[:180], content[:220]),
        )

    index_memory_record(cursor, sid, memory_id, title, content, tags, workspace_id=wid)
    conn.commit()
    conn.close()

    return {
        "status": "success",
        "duplicate": False,
        "message": "Saved to your Digital Memory and indexed for semantic search.",
        "memory_id": memory_id,
    }


@router.post("/add-to-revision")
def add_topic_to_revision(req: AddToRevisionRequest, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    title = (req.title or "").strip()[:240]
    if not title:
        raise HTTPException(status_code=400, detail="Topic title is required.")

    diff = req.difficulty if req.difficulty in ("Easy", "Medium", "Hard") else "Medium"

    conn = get_db()
    cursor = conn.cursor()

    subject_id = _find_or_create_subject(cursor, sid, wid, req.subject_id, req.subject_name or "")

    # Avoid duplicating topic with identical title in the same workspace
    cursor.execute(
        "SELECT id, title, subject_id FROM topics WHERE LOWER(title) = LOWER(?) AND student_id = ? AND workspace_id = ? LIMIT 1",
        (title, sid, wid),
    )
    existing = cursor.fetchone()
    if existing:
        conn.close()
        return {
            "status": "success",
            "duplicate": True,
            "topic_id": existing["id"],
            "subject_id": existing["subject_id"],
            "message": f"'{existing['title']}' is already in your Revision Planner.",
        }

    cursor.execute(
        "INSERT INTO topics (student_id, workspace_id, subject_id, title, difficulty, notes, attachments) VALUES (?, ?, ?, ?, ?, ?, '[]')",
        (sid, wid, subject_id, title, diff, (req.notes or "")[:8000]),
    )
    topic_id = cursor.lastrowid
    conn.commit()
    conn.close()

    return {
        "status": "success",
        "duplicate": False,
        "topic_id": topic_id,
        "subject_id": subject_id,
        "message": f"Added '{title}' to your Subjects & Revision Planner.",
    }


@router.post("/save-mcqs")
def save_generated_mcqs(req: SaveMcqsRequest, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    if not req.mcqs:
        raise HTTPException(status_code=400, detail="No MCQs provided to save.")

    conn = get_db()
    cursor = conn.cursor()

    topic_id = req.topic_id
    if topic_id:
        cursor.execute(
            "SELECT id FROM topics WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (topic_id, sid, wid),
        )
        if not cursor.fetchone():
            conn.close()
            raise HTTPException(status_code=404, detail="Selected topic not found.")
    else:
        subject_id = _find_or_create_subject(cursor, sid, wid, req.subject_id, "")
        cursor.execute(
            "SELECT id FROM topics WHERE LOWER(title) = LOWER(?) AND student_id = ? AND workspace_id = ? LIMIT 1",
            (req.topic_title.strip(), sid, wid),
        )
        trow = cursor.fetchone()
        if trow:
            topic_id = trow["id"]
        else:
            cursor.execute(
                "INSERT INTO topics (student_id, workspace_id, subject_id, title, difficulty, notes, attachments) VALUES (?, ?, ?, ?, 'Medium', 'Added with AI-generated MCQs', '[]')",
                (sid, wid, subject_id, req.topic_title.strip()[:240]),
            )
            topic_id = cursor.lastrowid

    added = 0
    skipped = 0
    for q in req.mcqs[:20]:
        q_text = str(q.get("question_text") or "").strip()
        corr = str(q.get("correct_option") or "").strip().upper()
        if not q_text or corr not in ("A", "B", "C", "D"):
            continue
        cursor.execute(
            "SELECT 1 FROM quiz_questions WHERE topic_id = ? AND LOWER(question_text) = LOWER(?)",
            (topic_id, q_text),
        )
        if cursor.fetchone():
            skipped += 1
            continue
        cursor.execute(
            """
            INSERT INTO quiz_questions (topic_id, question_text, option_a, option_b, option_c, option_d, correct_option, explanation, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ai_topic_intel')
            """,
            (
                topic_id,
                q_text,
                str(q.get("option_a") or "").strip(),
                str(q.get("option_b") or "").strip(),
                str(q.get("option_c") or "").strip(),
                str(q.get("option_d") or "").strip(),
                corr,
                str(q.get("explanation") or "").strip(),
            ),
        )
        added += 1

    conn.commit()
    conn.close()
    return {
        "status": "success",
        "topic_id": topic_id,
        "added_count": added,
        "skipped_duplicates": skipped,
        "message": f"Saved {added} MCQ(s) to Quiz Center" + (f" ({skipped} duplicate(s) skipped)." if skipped else "."),
    }


@router.post("/audio")
def generate_topic_audio(req: GenerateTopicAudioRequest, current_student: dict = Depends(get_current_student)):
    """Reuse the existing Audio Revision pipeline to create playable MP3 study audio."""
    title, text = build_audio_script_source(req.content_mode or "full_explanation", req.payload or {})
    if len(text) < 20:
        raise HTTPException(status_code=400, detail="Insufficient text to generate audio for this section.")

    mode_map = {
        "full_explanation": ("narration", "detailed"),
        "important_points": ("exam_prep", "medium"),
        "gist": ("summary", "short"),
        "definitions": ("exam_prep", "short"),
        "quick_revision": ("summary", "medium"),
    }
    rev_mode, dur_tier = mode_map.get((req.content_mode or "full_explanation").lower(), ("summary", "medium"))
    lang = "hi" if (req.language or "en").lower() == "hi" else "en"

    audio_req = AudioGenerateRequest(
        source_type="custom",
        title=title[:240],
        chapter_title=(req.payload.get("title") or "AI Topic Intelligence")[:180],
        subject_id=req.subject_id,
        topic_id=req.topic_id,
        custom_text=text,
        revision_mode=rev_mode,
        duration_tier=dur_tier,
        language=lang,
        force_regenerate=bool(req.force_regenerate),
    )
    return generate_audio_revision(audio_req, current_student=current_student)
