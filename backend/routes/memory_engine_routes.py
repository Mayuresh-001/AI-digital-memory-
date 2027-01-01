import base64
import hashlib
import json
import os
import re
import uuid
from datetime import datetime
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..auth import get_current_student
from ..database import get_db
from ..memory_engine import (
    ALLOWED_EXTENSIONS,
    EMBEDDING_MODEL_NAME,
    MAX_FILE_BYTES,
    answer_with_memory_assistant,
    chunk_text,
    compute_embedding,
    cosine_similarity_vec,
    extract_definitions,
    extract_formulas,
    extract_key_concepts,
    extract_text_from_bytes,
    generate_important_questions,
    generate_study_recommendations,
    generate_summary,
    get_ocr_capabilities,
    index_memory_record,
    semantic_search_student_knowledge,
)

router = APIRouter(prefix="/api/memory-engine", tags=["AI Digital Memory Engine"])

UPLOADS_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data", "uploads"))
VALID_MEMORY_TYPES = {
    "Notes",
    "Concepts",
    "Formulas",
    "Important Questions",
    "Personal Study Insights",
}


class MemoryCreateRequest(BaseModel):
    title: str
    content: str
    memory_type: str = "Notes"
    subject_id: Optional[int] = None
    topic_id: Optional[int] = None
    semester: Optional[str] = ""
    tags: Optional[List[str]] = []
    study_date: Optional[str] = None
    summary: Optional[str] = ""


class MemoryUpdateRequest(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    memory_type: Optional[str] = None
    subject_id: Optional[int] = None
    topic_id: Optional[int] = None
    semester: Optional[str] = None
    tags: Optional[List[str]] = None
    study_date: Optional[str] = None
    summary: Optional[str] = None


class DocumentUploadRequest(BaseModel):
    name: str
    data: str  # base64 or data URL
    mime_type: Optional[str] = "application/octet-stream"
    size: Optional[int] = None
    subject_id: Optional[int] = None
    topic_id: Optional[int] = None
    semester: Optional[str] = ""
    tags: Optional[List[str]] = []


class SemanticSearchRequest(BaseModel):
    query: str
    limit: Optional[int] = 12
    subject_id: Optional[int] = None
    memory_type: Optional[str] = None
    include_sessions: Optional[bool] = True


class AssistantQueryRequest(BaseModel):
    question: str
    compare_document_id: Optional[int] = None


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
    return out[:12]


def _safe_filename(name: str) -> str:
    base = os.path.basename((name or "").replace("\\", "/")).strip()
    base = re.sub(r"[^A-Za-z0-9._ \-()]", "_", base)
    return base[:180] or "uploaded_document"


def _decode_upload_data(raw_data: str) -> bytes:
    if not raw_data or not isinstance(raw_data, str):
        raise HTTPException(status_code=400, detail="Missing uploaded file content.")
    payload = raw_data.strip()
    if payload.startswith("data:") and "," in payload:
        payload = payload.split(",", 1)[1]
    try:
        decoded = base64.b64decode(payload, validate=False)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 file encoding.") from exc
    if len(decoded) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(decoded) > MAX_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds maximum allowed size of {MAX_FILE_BYTES // (1024 * 1024)} MB.",
        )
    return decoded


def _serialize_memory_row(cursor, row) -> dict:
    d = dict(row)
    cursor.execute("SELECT tag FROM memory_tags WHERE memory_id = ? AND student_id = ? ORDER BY tag ASC", (d["id"], d["student_id"]))
    d["tags"] = [r["tag"] for r in cursor.fetchall()]

    cursor.execute("""
    SELECT ms.id, ms.document_id, ms.session_id, ms.source_label, ms.excerpt, doc.original_filename
    FROM memory_sources ms
    LEFT JOIN documents doc ON ms.document_id = doc.id
    WHERE ms.memory_id = ? AND ms.student_id = ?
    """, (d["id"], d["student_id"]))
    d["sources"] = [dict(r) for r in cursor.fetchall()]
    return d


def _auto_match_subject(cursor, student_id: int, text: str) -> Optional[int]:
    """Auto-link extracted document to student's closest matching subject if not explicitly chosen."""
    cursor.execute("SELECT id, name, description FROM subjects WHERE student_id = ?", (student_id,))
    subjects = cursor.fetchall()
    if not subjects:
        return None
    doc_vec = compute_embedding(text[:2000])
    best_id, best_score = None, 0.0
    for s in subjects:
        s_vec = compute_embedding(f"{s['name']} {s['description'] or ''}")
        sc = cosine_similarity_vec(doc_vec, s_vec)
        if sc > best_score:
            best_score = sc
            best_id = s["id"]
    return best_id if best_score >= 0.20 else None


@router.get("/overview")
def get_memory_overview(current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT COUNT(*) as c FROM memories WHERE student_id = ? AND workspace_id = ?", (sid, wid))
    total_memories = cursor.fetchone()["c"]

    cursor.execute("SELECT COUNT(*) as c FROM documents WHERE student_id = ? AND workspace_id = ?", (sid, wid))
    total_documents = cursor.fetchone()["c"]

    cursor.execute("SELECT COUNT(*) as c FROM memory_chunks WHERE student_id = ? AND workspace_id = ?", (sid, wid))
    total_chunks = cursor.fetchone()["c"]

    cursor.execute("SELECT COUNT(*) as c FROM memory_embeddings WHERE student_id = ? AND workspace_id = ?", (sid, wid))
    total_embeddings = cursor.fetchone()["c"]

    cursor.execute("""
    SELECT COALESCE(s.id, 0) as subject_id,
           COALESCE(s.name, 'General / Unassigned') as subject_name,
           COALESCE(s.color, '#64748b') as subject_color,
           COUNT(m.id) as memory_count
    FROM memories m
    LEFT JOIN subjects s ON m.subject_id = s.id AND s.student_id = m.student_id AND s.workspace_id = m.workspace_id
    WHERE m.student_id = ? AND m.workspace_id = ?
    GROUP BY COALESCE(s.id, 0), COALESCE(s.name, 'General / Unassigned'), COALESCE(s.color, '#64748b')
    ORDER BY memory_count DESC
    """, (sid, wid))
    by_subject = [dict(r) for r in cursor.fetchall()]

    cursor.execute("""
    SELECT memory_type, COUNT(*) as count
    FROM memories
    WHERE student_id = ? AND workspace_id = ?
    GROUP BY memory_type
    """, (sid, wid))
    by_type = {r["memory_type"]: r["count"] for r in cursor.fetchall()}

    cursor.execute("""
    SELECT m.*, s.name as subject_name, s.color as subject_color, t.title as topic_title
    FROM memories m
    LEFT JOIN subjects s ON m.subject_id = s.id AND s.student_id = m.student_id AND s.workspace_id = m.workspace_id
    LEFT JOIN topics t ON m.topic_id = t.id AND t.student_id = m.student_id AND t.workspace_id = m.workspace_id
    WHERE m.student_id = ? AND m.workspace_id = ?
    ORDER BY m.updated_at DESC, m.id DESC
    LIMIT 6
    """, (sid, wid))
    recent = [_serialize_memory_row(cursor, r) for r in cursor.fetchall()]

    conn.close()
    return {
        "status": "success",
        "stats": {
            "total_memories": total_memories,
            "total_documents": total_documents,
            "total_chunks": total_chunks,
            "total_embeddings": total_embeddings,
            "embedding_model": EMBEDDING_MODEL_NAME,
            "llm_mode": "gemini-rag" if os.environ.get("GEMINI_API_KEY", "").strip() else "local-grounded-rag",
        },
        "by_subject": by_subject,
        "by_type": by_type,
        "recent_memories": recent,
    }


@router.get("/memories")
def list_memories(
    search: Optional[str] = "",
    subject_id: Optional[int] = None,
    topic_id: Optional[int] = None,
    semester: Optional[str] = "",
    memory_type: Optional[str] = "",
    tag: Optional[str] = "",
    current_student: dict = Depends(get_current_student),
):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()

    query = """
    SELECT m.*, s.name as subject_name, s.color as subject_color, t.title as topic_title
    FROM memories m
    LEFT JOIN subjects s ON m.subject_id = s.id AND s.student_id = m.student_id AND s.workspace_id = m.workspace_id
    LEFT JOIN topics t ON m.topic_id = t.id AND t.student_id = m.student_id AND t.workspace_id = m.workspace_id
    WHERE m.student_id = ? AND m.workspace_id = ?
    """
    params: List[Any] = [sid, wid]

    if subject_id:
        query += " AND m.subject_id = ?"
        params.append(subject_id)
    if topic_id:
        query += " AND m.topic_id = ?"
        params.append(topic_id)
    if semester:
        query += " AND LOWER(m.semester) = LOWER(?)"
        params.append(semester.strip())
    if memory_type:
        query += " AND m.memory_type = ?"
        params.append(memory_type.strip())
    if search:
        like = f"%{search.strip()}%"
        query += " AND (m.title LIKE ? OR m.content LIKE ? OR m.summary LIKE ?)"
        params.extend([like, like, like])
    if tag:
        query += " AND EXISTS (SELECT 1 FROM memory_tags mt WHERE mt.memory_id = m.id AND mt.student_id = m.student_id AND LOWER(mt.tag) = LOWER(?))"
        params.append(tag.strip())

    query += " ORDER BY m.updated_at DESC, m.id DESC"
    cursor.execute(query, params)
    memories = [_serialize_memory_row(cursor, r) for r in cursor.fetchall()]

    cursor.execute("SELECT DISTINCT tag FROM memory_tags WHERE student_id = ? ORDER BY tag ASC", (sid,))
    all_tags = [r["tag"] for r in cursor.fetchall()]

    cursor.execute("SELECT DISTINCT semester FROM memories WHERE student_id = ? AND semester != '' ORDER BY semester ASC", (sid,))
    all_semesters = [r["semester"] for r in cursor.fetchall()]

    conn.close()
    return {
        "status": "success",
        "memories": memories,
        "available_tags": all_tags,
        "available_semesters": all_semesters,
    }


@router.post("/memories")
def create_memory(req: MemoryCreateRequest, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    title = (req.title or "").strip()
    content = (req.content or "").strip()
    if not title or not content:
        raise HTTPException(status_code=400, detail="Memory title and content are required.")

    m_type = req.memory_type if req.memory_type in VALID_MEMORY_TYPES else "Notes"
    summary = (req.summary or "").strip() or generate_summary(content, max_sentences=2)
    study_date = (req.study_date or datetime.now().strftime("%Y-%m-%d")).strip()
    tags = _clean_tags(req.tags)

    conn = get_db()
    cursor = conn.cursor()

    # Validate subject/topic belong to current student's workspace
    subject_id = req.subject_id
    topic_id = req.topic_id
    if subject_id:
        cursor.execute("SELECT id FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?", (subject_id, sid, wid))
        if not cursor.fetchone():
            conn.close()
            raise HTTPException(status_code=404, detail="Selected subject not found.")
    if topic_id:
        cursor.execute("SELECT id, subject_id FROM topics WHERE id = ? AND student_id = ? AND workspace_id = ?", (topic_id, sid, wid))
        trow = cursor.fetchone()
        if not trow:
            conn.close()
            raise HTTPException(status_code=404, detail="Selected topic not found.")
        if not subject_id:
            subject_id = trow["subject_id"]

    cursor.execute("""
    INSERT INTO memories (student_id, workspace_id, subject_id, topic_id, semester, title, content, summary, memory_type, source_type, study_date)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', ?)
    """, (sid, wid, subject_id, topic_id, (req.semester or "").strip(), title, content, summary, m_type, study_date))
    memory_id = cursor.lastrowid

    for tg in tags:
        cursor.execute("INSERT OR IGNORE INTO memory_tags (student_id, workspace_id, memory_id, tag) VALUES (?, ?, ?, ?)", (sid, wid, memory_id, tg))

    cursor.execute("""
    INSERT INTO memory_sources (student_id, workspace_id, memory_id, source_label, excerpt)
    VALUES (?, ?, ?, 'Manual Entry', ?)
    """, (sid, wid, memory_id, content[:220]))

    index_memory_record(cursor, sid, memory_id, title, content, tags, workspace_id=wid)

    conn.commit()
    cursor.execute("""
    SELECT m.*, s.name as subject_name, s.color as subject_color, t.title as topic_title
    FROM memories m
    LEFT JOIN subjects s ON m.subject_id = s.id
    LEFT JOIN topics t ON m.topic_id = t.id
    WHERE m.id = ? AND m.student_id = ?
    """, (memory_id, sid))
    created = _serialize_memory_row(cursor, cursor.fetchone())
    conn.close()

    return {"status": "success", "message": "Academic memory saved and indexed for semantic search.", "memory": created}


@router.get("/memories/{memory_id}")
def get_memory_detail(memory_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT m.*, s.name as subject_name, s.color as subject_color, t.title as topic_title
    FROM memories m
    LEFT JOIN subjects s ON m.subject_id = s.id AND s.student_id = m.student_id AND s.workspace_id = m.workspace_id
    LEFT JOIN topics t ON m.topic_id = t.id AND t.student_id = m.student_id AND t.workspace_id = m.workspace_id
    WHERE m.id = ? AND m.student_id = ? AND m.workspace_id = ?
    """, (memory_id, sid, wid))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Memory not found.")
    mem = _serialize_memory_row(cursor, row)
    conn.close()
    return {"status": "success", "memory": mem}


@router.put("/memories/{memory_id}")
def update_memory(memory_id: int, req: MemoryUpdateRequest, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM memories WHERE id = ? AND student_id = ? AND workspace_id = ?", (memory_id, sid, wid))
    existing = cursor.fetchone()
    if not existing:
        conn.close()
        raise HTTPException(status_code=404, detail="Memory not found.")
    ex = dict(existing)

    title = (req.title if req.title is not None else ex["title"]).strip()
    content = (req.content if req.content is not None else ex["content"]).strip()
    if not title or not content:
        conn.close()
        raise HTTPException(status_code=400, detail="Memory title and content cannot be empty.")

    m_type = req.memory_type if (req.memory_type in VALID_MEMORY_TYPES) else ex["memory_type"]
    subject_id = req.subject_id if req.subject_id is not None else ex["subject_id"]
    topic_id = req.topic_id if req.topic_id is not None else ex["topic_id"]
    if subject_id:
        cursor.execute("SELECT id FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?", (subject_id, sid, wid))
        if not cursor.fetchone():
            conn.close()
            raise HTTPException(status_code=404, detail="Selected subject not found.")
    if topic_id:
        cursor.execute("SELECT id FROM topics WHERE id = ? AND student_id = ? AND workspace_id = ?", (topic_id, sid, wid))
        if not cursor.fetchone():
            conn.close()
            raise HTTPException(status_code=404, detail="Selected topic not found.")
    semester = (req.semester if req.semester is not None else ex["semester"]).strip()
    study_date = (req.study_date if req.study_date is not None else (ex["study_date"] or "")).strip()
    summary = (req.summary if req.summary is not None and req.summary.strip() else generate_summary(content, max_sentences=2)).strip()

    cursor.execute("""
    UPDATE memories
    SET title = ?, content = ?, summary = ?, memory_type = ?, subject_id = ?, topic_id = ?, semester = ?, study_date = ?, updated_at = CURRENT_TIMESTAMP
    WHERE id = ? AND student_id = ? AND workspace_id = ?
    """, (title, content, summary, m_type, subject_id, topic_id, semester, study_date, memory_id, sid, wid))

    tags = None
    if req.tags is not None:
        tags = _clean_tags(req.tags)
        cursor.execute("DELETE FROM memory_tags WHERE memory_id = ? AND student_id = ? AND workspace_id = ?", (memory_id, sid, wid))
        for tg in tags:
            cursor.execute("INSERT OR IGNORE INTO memory_tags (student_id, workspace_id, memory_id, tag) VALUES (?, ?, ?, ?)", (sid, wid, memory_id, tg))
    else:
        cursor.execute("SELECT tag FROM memory_tags WHERE memory_id = ? AND student_id = ? AND workspace_id = ?", (memory_id, sid, wid))
        tags = [r["tag"] for r in cursor.fetchall()]

    index_memory_record(cursor, sid, memory_id, title, content, tags, workspace_id=wid)
    conn.commit()

    cursor.execute("""
    SELECT m.*, s.name as subject_name, s.color as subject_color, t.title as topic_title
    FROM memories m
    LEFT JOIN subjects s ON m.subject_id = s.id AND s.student_id = m.student_id AND s.workspace_id = m.workspace_id
    LEFT JOIN topics t ON m.topic_id = t.id AND t.student_id = m.student_id AND t.workspace_id = m.workspace_id
    WHERE m.id = ? AND m.student_id = ? AND m.workspace_id = ?
    """, (memory_id, sid, wid))
    updated = _serialize_memory_row(cursor, cursor.fetchone())
    conn.close()
    return {"status": "success", "message": "Memory updated and re-indexed.", "memory": updated}


@router.delete("/memories/{memory_id}")
def delete_memory(memory_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM memories WHERE id = ? AND student_id = ? AND workspace_id = ?", (memory_id, sid, wid))
    if not cursor.fetchone():
        conn.close()
        raise HTTPException(status_code=404, detail="Memory not found.")

    cursor.execute("SELECT id FROM memory_chunks WHERE memory_id = ? AND student_id = ? AND workspace_id = ? AND document_id IS NULL", (memory_id, sid, wid))
    for r in cursor.fetchall():
        cursor.execute("DELETE FROM memory_embeddings WHERE student_id = ? AND workspace_id = ? AND target_type = 'chunk' AND target_id = ?", (sid, wid, r["id"]))
    cursor.execute("DELETE FROM memory_embeddings WHERE student_id = ? AND workspace_id = ? AND target_type = 'memory' AND target_id = ?", (sid, wid, memory_id))
    cursor.execute("DELETE FROM memories WHERE id = ? AND student_id = ? AND workspace_id = ?", (memory_id, sid, wid))
    conn.commit()
    conn.close()
    return {"status": "success", "message": "Memory deleted."}


@router.get("/documents")
def list_documents(current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT d.*, s.name as subject_name, s.color as subject_color, t.title as topic_title,
           dp.status as processing_status, dp.extractor_used, dp.char_count,
           dp.chunk_count, dp.memory_count, dp.error_message, dp.completed_at
    FROM documents d
    LEFT JOIN subjects s ON d.subject_id = s.id AND s.student_id = d.student_id AND s.workspace_id = d.workspace_id
    LEFT JOIN topics t ON d.topic_id = t.id AND t.student_id = d.student_id AND t.workspace_id = d.workspace_id
    LEFT JOIN document_processing dp ON dp.id = (
        SELECT id FROM document_processing WHERE document_id = d.id AND student_id = d.student_id AND workspace_id = d.workspace_id ORDER BY id DESC LIMIT 1
    )
    WHERE d.student_id = ? AND d.workspace_id = ?
    ORDER BY d.uploaded_at DESC, d.id DESC
    """, (sid, wid))
    docs = []
    for r in cursor.fetchall():
        item = dict(r)
        item["key_concepts"] = json.loads(item.pop("key_concepts_json", "[]") or "[]")
        item["definitions"] = json.loads(item.pop("definitions_json", "[]") or "[]")
        item["formulas"] = json.loads(item.pop("formulas_json", "[]") or "[]")
        # Omit bulky full text and internal disk path from list payload
        item.pop("extracted_text", None)
        item.pop("stored_path", None)
        docs.append(item)
    conn.close()
    return {"status": "success", "documents": docs}


@router.post("/documents/upload")
def upload_and_process_document(req: DocumentUploadRequest, current_student: dict = Depends(get_current_student)):
    sid = current_student["id"]
    safe_name = _safe_filename(req.name)
    _, ext = os.path.splitext(safe_name)
    ext = ext.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format '{ext or 'unknown'}'. Allowed formats: PDF, DOCX, PPTX, PPT, TXT, MD, PNG, JPG, JPEG, WEBP, BMP, TIFF.",
        )

    raw_bytes = _decode_upload_data(req.data)
    file_hash = hashlib.sha256(raw_bytes).hexdigest()

    conn = get_db()
    cursor = conn.cursor()

    # Duplicate upload prevention (per student, SHA-256 content hash)
    wid = current_student["workspace_id"]
    cursor.execute("""
    SELECT d.id, d.original_filename, d.file_ext, d.file_size, d.subject_id, d.summary,
           d.key_concepts_json, d.definitions_json, d.formulas_json,
           dp.status as processing_status, dp.extractor_used, dp.char_count, dp.chunk_count, dp.memory_count
    FROM documents d
    LEFT JOIN document_processing dp ON dp.id = (
        SELECT id FROM document_processing WHERE document_id = d.id AND student_id = d.student_id AND workspace_id = d.workspace_id ORDER BY id DESC LIMIT 1
    )
    WHERE d.student_id = ? AND d.workspace_id = ? AND d.file_hash = ? AND dp.status = 'completed'
    ORDER BY d.id DESC LIMIT 1
    """, (sid, wid, file_hash))
    dup = cursor.fetchone()
    if dup:
        dup_d = dict(dup)
        conn.close()
        return {
            "status": "duplicate",
            "duplicate": True,
            "message": f"'{safe_name}' matches already-processed document '{dup_d['original_filename']}'. Skipped duplicate reprocessing.",
            "document": {
                "id": dup_d["id"],
                "original_filename": dup_d["original_filename"],
                "file_ext": dup_d["file_ext"],
                "file_size": dup_d["file_size"],
                "subject_id": dup_d["subject_id"],
                "processing_status": dup_d["processing_status"],
                "extractor_used": dup_d["extractor_used"],
                "char_count": dup_d["char_count"],
                "chunk_count": dup_d["chunk_count"],
                "memory_count": dup_d["memory_count"],
                "summary": dup_d["summary"],
                "key_concepts": json.loads(dup_d.get("key_concepts_json") or "[]"),
                "definitions": json.loads(dup_d.get("definitions_json") or "[]"),
                "formulas": json.loads(dup_d.get("formulas_json") or "[]"),
            },
        }

    # Save original file securely inside workspace + student-isolated folder
    student_dir = os.path.join(UPLOADS_ROOT, f"ws_{wid}_student_{sid}")
    os.makedirs(student_dir, exist_ok=True)
    stored_filename = f"{uuid.uuid4().hex}{ext}"
    stored_path = os.path.join(student_dir, stored_filename)
    with open(stored_path, "wb") as f:
        f.write(raw_bytes)

    # Validate explicit subject/topic ownership if supplied
    subject_id = req.subject_id
    topic_id = req.topic_id
    if subject_id:
        cursor.execute("SELECT id FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?", (subject_id, sid, wid))
        if not cursor.fetchone():
            subject_id = None
    if topic_id:
        cursor.execute("SELECT id, subject_id FROM topics WHERE id = ? AND student_id = ? AND workspace_id = ?", (topic_id, sid, wid))
        tr = cursor.fetchone()
        if tr:
            if not subject_id:
                subject_id = tr["subject_id"]
        else:
            topic_id = None

    # Create document + processing record (explicit defaults for MySQL 8 strict mode)
    cursor.execute("""
    INSERT INTO documents (
        student_id, workspace_id, subject_id, topic_id, semester, original_filename, stored_path,
        mime_type, file_size, file_ext, file_hash,
        extracted_text, summary, key_concepts_json, definitions_json, formulas_json
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', '[]', '[]', '[]')
    """, (sid, wid, subject_id, topic_id, (req.semester or "").strip(), safe_name, stored_path, req.mime_type or "application/octet-stream", len(raw_bytes), ext, file_hash))
    doc_id = cursor.lastrowid

    cursor.execute("""
    INSERT INTO document_processing (
        document_id, student_id, workspace_id, status, extractor_used, char_count, chunk_count, memory_count, error_message
    )
    VALUES (?, ?, ?, 'processing', '', 0, 0, 0, '')
    """, (doc_id, sid, wid))
    proc_id = cursor.lastrowid
    conn.commit()

    tags = _clean_tags((req.tags or []) + [ext.lstrip(".").upper(), "Uploaded Document"])
    today_str = datetime.now().strftime("%Y-%m-%d")

    try:
        extracted_text, extractor_name = extract_text_from_bytes(raw_bytes, ext)
        summary = generate_summary(extracted_text, max_sentences=4)
        concepts = extract_key_concepts(extracted_text, max_items=10)
        definitions = extract_definitions(extracted_text, max_items=8)
        formulas = extract_formulas(extracted_text, max_items=10)
        chunks = chunk_text(extracted_text, max_chars=620, overlap_chars=90)

        if not subject_id:
            subject_id = _auto_match_subject(cursor, sid, f"{safe_name} {summary} {' '.join(concepts)}")

        cursor.execute("""
        UPDATE documents
        SET subject_id = ?, extracted_text = ?, summary = ?, key_concepts_json = ?, definitions_json = ?, formulas_json = ?
        WHERE id = ? AND student_id = ?
        """, (
            subject_id,
            extracted_text,
            summary,
            json.dumps(concepts),
            json.dumps(definitions),
            json.dumps(formulas),
            doc_id,
            sid,
        ))

        created_memory_ids: List[int] = []

        # 1. Auto-create main Document Summary Memory
        doc_title = os.path.splitext(safe_name)[0].replace("_", " ").strip() or safe_name
        summary_body = summary
        if concepts:
            summary_body += f"\n\nKey Concepts: {', '.join(concepts)}"
        cursor.execute("""
        INSERT INTO memories (student_id, workspace_id, subject_id, topic_id, semester, title, content, summary, memory_type, source_type, study_date)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Notes', 'document', ?)
        """, (sid, wid, subject_id, topic_id, (req.semester or "").strip(), f"{doc_title} — Summary", summary_body, summary, today_str))
        sum_mem_id = cursor.lastrowid
        created_memory_ids.append(sum_mem_id)
        for tg in tags + concepts[:3]:
            clean_t = tg[:40].strip()
            if clean_t:
                cursor.execute("INSERT OR IGNORE INTO memory_tags (student_id, workspace_id, memory_id, tag) VALUES (?, ?, ?, ?)", (sid, wid, sum_mem_id, clean_t))
        cursor.execute("""
        INSERT INTO memory_sources (student_id, workspace_id, memory_id, document_id, source_label, excerpt)
        VALUES (?, ?, ?, ?, ?, ?)
        """, (sid, wid, sum_mem_id, doc_id, safe_name, summary[:240]))
        index_memory_record(cursor, sid, sum_mem_id, f"{doc_title} — Summary", summary_body, tags + concepts[:3], workspace_id=wid)

        # 2. Auto-create Key Definitions Concept Memory (if extracted)
        if definitions:
            def_text = "\n".join(f"- {d['term']}: {d['definition']}" for d in definitions)
            cursor.execute("""
            INSERT INTO memories (student_id, workspace_id, subject_id, topic_id, semester, title, content, summary, memory_type, source_type, study_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Concepts', 'document', ?)
            """, (sid, wid, subject_id, topic_id, (req.semester or "").strip(), f"{doc_title} — Key Definitions", def_text, f"{len(definitions)} key definitions extracted from {safe_name}.", today_str))
            def_mem_id = cursor.lastrowid
            created_memory_ids.append(def_mem_id)
            for tg in tags + ["Definitions"]:
                cursor.execute("INSERT OR IGNORE INTO memory_tags (student_id, workspace_id, memory_id, tag) VALUES (?, ?, ?, ?)", (sid, wid, def_mem_id, tg[:40]))
            cursor.execute("""
            INSERT INTO memory_sources (student_id, workspace_id, memory_id, document_id, source_label, excerpt)
            VALUES (?, ?, ?, ?, ?, ?)
            """, (sid, wid, def_mem_id, doc_id, safe_name, def_text[:240]))
            index_memory_record(cursor, sid, def_mem_id, f"{doc_title} — Key Definitions", def_text, tags, workspace_id=wid)

        # 3. Auto-create Extracted Formulas Memory (if extracted)
        if formulas:
            eq_text = "\n".join(f"- {eq}" for eq in formulas)
            cursor.execute("""
            INSERT INTO memories (student_id, workspace_id, subject_id, topic_id, semester, title, content, summary, memory_type, source_type, study_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Formulas', 'document', ?)
            """, (sid, wid, subject_id, topic_id, (req.semester or "").strip(), f"{doc_title} — Formulas & Equations", eq_text, f"{len(formulas)} formulas extracted from {safe_name}.", today_str))
            eq_mem_id = cursor.lastrowid
            created_memory_ids.append(eq_mem_id)
            for tg in tags + ["Formulas"]:
                cursor.execute("INSERT OR IGNORE INTO memory_tags (student_id, workspace_id, memory_id, tag) VALUES (?, ?, ?, ?)", (sid, wid, eq_mem_id, tg[:40]))
            cursor.execute("""
            INSERT INTO memory_sources (student_id, workspace_id, memory_id, document_id, source_label, excerpt)
            VALUES (?, ?, ?, ?, ?, ?)
            """, (sid, wid, eq_mem_id, doc_id, safe_name, eq_text[:240]))
            index_memory_record(cursor, sid, eq_mem_id, f"{doc_title} — Formulas & Equations", eq_text, tags, workspace_id=wid)

        # 4. Store document chunks + chunk vector embeddings linked to the document & summary memory
        for ch in chunks:
            cursor.execute("""
            INSERT INTO memory_chunks (student_id, workspace_id, memory_id, document_id, chunk_index, chunk_label, content)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (sid, wid, sum_mem_id, doc_id, ch["chunk_index"], ch["chunk_label"], ch["content"]))
            chunk_id = cursor.lastrowid
            cvec = compute_embedding(f"{safe_name} {ch['content']}")
            cursor.execute("""
            INSERT OR REPLACE INTO memory_embeddings (student_id, workspace_id, target_type, target_id, model_name, dimensions, vector_json, updated_at)
            VALUES (?, ?, 'chunk', ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """, (sid, wid, chunk_id, EMBEDDING_MODEL_NAME, len(cvec), json.dumps(cvec)))

        cursor.execute("""
        UPDATE document_processing
        SET status = 'completed', extractor_used = ?, char_count = ?, chunk_count = ?, memory_count = ?, completed_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """, (extractor_name, len(extracted_text), len(chunks), len(created_memory_ids), proc_id))
        conn.commit()
        conn.close()

        return {
            "status": "success",
            "message": f"Processed '{safe_name}': extracted {len(chunks)} searchable chunks and created {len(created_memory_ids)} structured memor{'y' if len(created_memory_ids) == 1 else 'ies'}.",
            "document": {
                "id": doc_id,
                "original_filename": safe_name,
                "file_ext": ext,
                "file_size": len(raw_bytes),
                "subject_id": subject_id,
                "processing_status": "completed",
                "extractor_used": extractor_name,
                "char_count": len(extracted_text),
                "chunk_count": len(chunks),
                "memory_count": len(created_memory_ids),
                "summary": summary,
                "key_concepts": concepts,
                "definitions": definitions,
                "formulas": formulas,
                "created_memory_ids": created_memory_ids,
            },
        }
    except Exception as exc:
        err_msg = str(exc) or "Document extraction failed."
        cursor.execute("""
        UPDATE document_processing
        SET status = 'failed', error_message = ?, completed_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """, (err_msg[:500], proc_id))
        conn.commit()
        conn.close()
        return {
            "status": "partial_error",
            "message": f"Uploaded '{safe_name}', but processing failed: {err_msg}",
            "document": {
                "id": doc_id,
                "original_filename": safe_name,
                "file_ext": ext,
                "file_size": len(raw_bytes),
                "processing_status": "failed",
                "error_message": err_msg,
            },
        }


@router.get("/documents/{doc_id}")
def get_document_detail(doc_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT d.*, s.name as subject_name, s.color as subject_color, t.title as topic_title,
           dp.status as processing_status, dp.extractor_used, dp.char_count,
           dp.chunk_count, dp.memory_count, dp.error_message, dp.started_at, dp.completed_at
    FROM documents d
    LEFT JOIN subjects s ON d.subject_id = s.id AND s.student_id = d.student_id AND s.workspace_id = d.workspace_id
    LEFT JOIN topics t ON d.topic_id = t.id AND t.student_id = d.student_id AND t.workspace_id = d.workspace_id
    LEFT JOIN document_processing dp ON dp.id = (
        SELECT id FROM document_processing WHERE document_id = d.id AND student_id = d.student_id AND workspace_id = d.workspace_id ORDER BY id DESC LIMIT 1
    )
    WHERE d.id = ? AND d.student_id = ? AND d.workspace_id = ?
    """, (doc_id, sid, wid))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Document not found.")

    doc = dict(row)
    doc["key_concepts"] = json.loads(doc.pop("key_concepts_json", "[]") or "[]")
    doc["definitions"] = json.loads(doc.pop("definitions_json", "[]") or "[]")
    doc["formulas"] = json.loads(doc.pop("formulas_json", "[]") or "[]")
    doc.pop("stored_path", None)

    cursor.execute("""
    SELECT id, chunk_index, chunk_label, content
    FROM memory_chunks
    WHERE document_id = ? AND student_id = ? AND workspace_id = ?
    ORDER BY chunk_index ASC
    """, (doc_id, sid, wid))
    doc["chunks"] = [dict(r) for r in cursor.fetchall()]

    cursor.execute("""
    SELECT DISTINCT m.id, m.title, m.memory_type, m.summary
    FROM memories m
    JOIN memory_sources ms ON ms.memory_id = m.id
    WHERE ms.document_id = ? AND ms.student_id = ? AND ms.workspace_id = ?
    """, (doc_id, sid, wid))
    doc["linked_memories"] = [dict(r) for r in cursor.fetchall()]

    conn.close()
    return {"status": "success", "document": doc}


@router.get("/documents/{doc_id}/download")
def download_document(doc_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT original_filename, stored_path, mime_type FROM documents WHERE id = ? AND student_id = ? AND workspace_id = ?", (doc_id, sid, wid))
    row = cursor.fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found.")

    stored_path = os.path.abspath(row["stored_path"])
    allowed_dirs = (
        os.path.abspath(os.path.join(UPLOADS_ROOT, f"ws_{wid}_student_{sid}")),
        os.path.abspath(os.path.join(UPLOADS_ROOT, f"student_{sid}")),
    )
    if not any(stored_path.startswith(d) for d in allowed_dirs) or not os.path.isfile(stored_path):
        raise HTTPException(status_code=404, detail="Original document file is unavailable on disk.")
    return FileResponse(stored_path, filename=row["original_filename"], media_type=row["mime_type"] or "application/octet-stream")


@router.delete("/documents/{doc_id}")
def delete_document(doc_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT stored_path FROM documents WHERE id = ? AND student_id = ? AND workspace_id = ?", (doc_id, sid, wid))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Document not found.")

    stored_path = row["stored_path"]
    # Remove chunk embeddings before cascading document deletion
    cursor.execute("SELECT id FROM memory_chunks WHERE document_id = ? AND student_id = ? AND workspace_id = ?", (doc_id, sid, wid))
    for r in cursor.fetchall():
        cursor.execute("DELETE FROM memory_embeddings WHERE student_id = ? AND workspace_id = ? AND target_type = 'chunk' AND target_id = ?", (sid, wid, r["id"]))
    cursor.execute("DELETE FROM documents WHERE id = ? AND student_id = ? AND workspace_id = ?", (doc_id, sid, wid))
    conn.commit()
    conn.close()

    if stored_path and os.path.isfile(stored_path):
        try:
            os.remove(stored_path)
        except OSError:
            pass
    return {"status": "success", "message": "Document and extracted chunks deleted."}


@router.post("/search")
def semantic_search(req: SemanticSearchRequest, current_student: dict = Depends(get_current_student)):
    query = (req.query or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="Search query cannot be empty.")
    conn = get_db()
    res = semantic_search_student_knowledge(
        conn,
        student_id=current_student["id"],
        query=query,
        limit=max(1, min(30, req.limit or 12)),
        subject_id=req.subject_id,
        memory_type=req.memory_type or None,
        include_sessions=True if req.include_sessions is None else req.include_sessions,
    )
    conn.close()
    return {"status": "success", **res}


@router.post("/assistant")
def memory_assistant(req: AssistantQueryRequest, current_student: dict = Depends(get_current_student)):
    conn = get_db()
    res = answer_with_memory_assistant(
        conn,
        student_id=current_student["id"],
        question=req.question,
        compare_document_id=req.compare_document_id,
    )
    conn.close()
    return {"status": "success", **res}


@router.post("/documents/{doc_id}/generate-questions")
def generate_document_questions(doc_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT original_filename, extracted_text FROM documents WHERE id = ? AND student_id = ? AND workspace_id = ?", (doc_id, sid, wid))
    row = cursor.fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found.")
    res = generate_important_questions(row["extracted_text"] or "", doc_title=row["original_filename"], max_questions=5)
    return {"status": "success", "document_id": doc_id, "document_name": row["original_filename"], **res}


@router.get("/recommendations")
def memory_study_recommendations(current_student: dict = Depends(get_current_student)):
    conn = get_db()
    res = generate_study_recommendations(conn, current_student["id"])
    conn.close()
    return {"status": "success", **res}


@router.get("/ocr-status")
def memory_ocr_status(current_student: dict = Depends(get_current_student)):
    return {"status": "success", **get_ocr_capabilities()}


@router.post("/sync-sessions")
def sync_study_sessions_to_memories(current_student: dict = Depends(get_current_student)):
    """Import existing student study_sessions notes into the AI Memory Engine (idempotent)."""
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT ss.*, t.title as topic_title, t.notes as topic_notes, t.subject_id
    FROM study_sessions ss
    JOIN topics t ON ss.topic_id = t.id AND t.student_id = ? AND t.workspace_id = ?
    WHERE ss.student_id = ? AND ss.workspace_id = ?
      AND NOT EXISTS (
          SELECT 1 FROM memory_sources ms WHERE ms.student_id = ? AND ms.workspace_id = ? AND ms.session_id = ss.id
      )
    """, (sid, wid, sid, wid, sid, wid))
    rows = cursor.fetchall()
    imported = 0
    for r in rows:
        d = dict(r)
        content_parts = [p for p in [d.get("notes", "").strip(), d.get("topic_notes", "").strip()] if p]
        content = "\n".join(content_parts) or f"Completed study session for {d['topic_title']} ({d['duration_minutes']} mins)."
        title = f"{d['topic_title']} (Session {d['study_date']})"
        summary = generate_summary(content, max_sentences=2)
        cursor.execute("""
        INSERT INTO memories (student_id, workspace_id, subject_id, topic_id, semester, title, content, summary, memory_type, source_type, study_date)
        VALUES (?, ?, ?, ?, '', ?, ?, ?, 'Personal Study Insights', 'session', ?)
        """, (sid, wid, d["subject_id"], d["topic_id"], title, content, summary, d["study_date"]))
        mem_id = cursor.lastrowid
        cursor.execute("INSERT OR IGNORE INTO memory_tags (student_id, workspace_id, memory_id, tag) VALUES (?, ?, ?, ?)", (sid, wid, mem_id, "Study Session"))
        cursor.execute("INSERT OR IGNORE INTO memory_tags (student_id, workspace_id, memory_id, tag) VALUES (?, ?, ?, ?)", (sid, wid, mem_id, d.get("difficulty") or "Medium"))
        cursor.execute("""
        INSERT INTO memory_sources (student_id, workspace_id, memory_id, session_id, source_label, excerpt)
        VALUES (?, ?, ?, ?, ?, ?)
        """, (sid, wid, mem_id, d["id"], f"Study Session ({d['study_date']})", content[:220]))
        index_memory_record(cursor, sid, mem_id, title, content, ["Study Session", d.get("difficulty") or "Medium"], workspace_id=wid)
        imported += 1
    conn.commit()
    conn.close()
    return {
        "status": "success",
        "imported_count": imported,
        "message": f"Imported {imported} study session(s) into the AI Digital Memory Engine." if imported else "All study sessions are already synced to your memory engine.",
    }
