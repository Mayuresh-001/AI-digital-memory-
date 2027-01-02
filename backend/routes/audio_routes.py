"""
AI Audio Revision & Personal Knowledge Library API Routes
=========================================================
Every endpoint enforces authenticated JWT + multi-tenant workspace isolation:
WHERE student_id = ? AND workspace_id = ?
Generated MP3 files are stored privately under data/audio/ws_{wid}_student_{sid}/.
"""

import os
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..audio_service import (
    AUDIO_ROOT,
    DURATION_TIERS,
    LANGUAGE_REGISTRY,
    REVISION_MODES,
    compute_audio_hash,
    generate_audio_revision_script,
    generate_audio_sections,
    get_audio_capabilities,
    synthesize_speech_to_file,
)
from ..auth import get_current_student
from ..database import get_db
from ..revision_planner import get_student_revision_plan

router = APIRouter(prefix="/api/audio", tags=["AI Audio Revision & Knowledge Library"])


class AudioGenerateRequest(BaseModel):
    source_type: str = "custom"  # document | memory | topic | custom (subject+chapter)
    source_id: Optional[int] = None
    title: Optional[str] = ""
    chapter_title: Optional[str] = ""
    subject_id: Optional[int] = None
    topic_id: Optional[int] = None
    chapter_id: Optional[int] = None
    custom_text: Optional[str] = ""
    revision_mode: Optional[str] = "summary"  # summary | podcast | exam_prep | narration
    duration_tier: Optional[str] = "medium"   # short | medium | detailed
    language: Optional[str] = "en"            # en | hi
    voice_name: Optional[str] = ""
    force_regenerate: Optional[bool] = False


class AudioRegenerateRequest(BaseModel):
    revision_mode: Optional[str] = None
    duration_tier: Optional[str] = None
    language: Optional[str] = None
    voice_name: Optional[str] = None


class AudioSaveToggleRequest(BaseModel):
    is_saved: Optional[bool] = None


class AudioProgressRequest(BaseModel):
    position_seconds: float = 0.0
    playback_speed: float = 1.0
    completed: Optional[bool] = False
    log_history: Optional[bool] = False


class AudioBookmarkRequest(BaseModel):
    position_seconds: float
    label: str
    note: Optional[str] = ""


def _serialize_segment(row) -> dict:
    d = dict(row)
    has_file = bool(d.get("audio_path") and os.path.isfile(d["audio_path"]) and int(d.get("file_size") or 0) > 0)
    return {
        "id": d["id"],
        "audio_id": d["audio_id"],
        "segment_index": int(d.get("segment_index") or 0),
        "section_title": d.get("section_title") or f"Section {int(d.get('segment_index') or 0) + 1}",
        "script_text": d.get("script_text") or "",
        "file_size": int(d.get("file_size") or 0),
        "duration_seconds": round(float(d.get("duration_seconds") or 0.0), 1),
        "tts_provider": d.get("tts_provider") or "browser-tts",
        "status": d.get("status") or ("completed" if has_file else "failed"),
        "error_message": d.get("error_message") or "",
        "last_position_seconds": round(float(d.get("last_position_seconds") or 0.0), 1),
        "has_audio_file": has_file,
    }


def _load_segments(cursor, audio_id: int, sid: int, wid: int) -> list:
    cursor.execute(
        "SELECT * FROM audio_segments WHERE audio_id = ? AND student_id = ? AND workspace_id = ? ORDER BY segment_index ASC, id ASC",
        (audio_id, sid, wid),
    )
    return [_serialize_segment(r) for r in cursor.fetchall()]


def _compute_generation_status(segments: list, has_audio_file: bool) -> str:
    if segments:
        done = sum(1 for s in segments if s["status"] == "completed")
        failed = sum(1 for s in segments if s["status"] == "failed")
        if done == len(segments):
            return "completed"
        if done > 0 and failed > 0:
            return "partial"
        if failed == len(segments):
            return "failed"
    return "completed" if has_audio_file else "browser-tts"


def _serialize_audio(row, include_script: bool = False, bookmarks: Optional[list] = None, segments: Optional[list] = None) -> dict:
    d = dict(row)
    has_file = bool(d.get("audio_path") and os.path.isfile(d["audio_path"]) and d.get("file_size", 0) > 0)
    gen_status = _compute_generation_status(segments or [], has_file)
    out = {
        "id": d["id"],
        "student_id": d["student_id"],
        "workspace_id": d["workspace_id"],
        "subject_id": d.get("subject_id"),
        "subject_name": d.get("subject_name") or "General",
        "subject_color": d.get("subject_color") or "#2563eb",
        "topic_id": d.get("topic_id"),
        "topic_title": d.get("topic_title") or "",
        "document_id": d.get("document_id"),
        "memory_id": d.get("memory_id"),
        "chapter_title": d.get("chapter_title") or "",
        "title": d["title"],
        "revision_mode": d["revision_mode"],
        "duration_tier": d["duration_tier"],
        "language": d["language"],
        "voice_name": d.get("voice_name") or "",
        "audio_mime": d.get("audio_mime") or "audio/mpeg",
        "file_size": d.get("file_size") or 0,
        "duration_seconds": round(float(d.get("duration_seconds") or 0.0), 1),
        "tts_provider": d.get("tts_provider") or "browser-tts",
        "ai_mode": d.get("ai_mode") or "local-extractive",
        "has_audio_file": has_file,
        "generation_status": gen_status,
        "segment_count": len(segments) if segments is not None else 0,
        "is_saved": bool(d.get("is_saved")),
        "last_position_seconds": round(float(d.get("last_position_seconds") or 0.0), 1),
        "playback_speed": round(float(d.get("playback_speed") or 1.0), 2),
        "play_count": int(d.get("play_count") or 0),
        "last_played_at": d.get("last_played_at") or "",
        "created_at": d.get("created_at") or "",
        "updated_at": d.get("updated_at") or "",
    }
    if include_script:
        out["script_text"] = d.get("script_text") or ""
    else:
        script_preview = (d.get("script_text") or "").strip().replace("\n", " ")
        out["script_preview"] = script_preview[:200] + ("..." if len(script_preview) > 200 else "")
    if bookmarks is not None:
        out["bookmarks"] = bookmarks
    if segments is not None:
        out["segments"] = segments
    return out


def _resolve_source_content(cursor, sid: int, wid: int, req: AudioGenerateRequest) -> dict:
    stype = (req.source_type or "custom").lower().strip()
    subject_id = req.subject_id
    topic_id = req.topic_id or req.chapter_id
    document_id = None
    memory_id = None
    title = (req.title or "").strip()
    chapter_title = (req.chapter_title or "").strip()
    source_text = ""

    # Strictly validate explicit subject ownership & chapter-to-subject relationship first
    subject_name = ""
    if subject_id:
        cursor.execute(
            "SELECT id, name, description FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (subject_id, sid, wid),
        )
        srow = cursor.fetchone()
        if not srow:
            raise HTTPException(status_code=404, detail="Selected subject not found in your workspace.")
        subject_name = srow["name"] or ""

    topic_row = None
    if topic_id:
        cursor.execute(
            "SELECT id, title, notes, subject_id FROM topics WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (topic_id, sid, wid),
        )
        topic_row = cursor.fetchone()
        if not topic_row:
            raise HTTPException(status_code=404, detail="Selected chapter / unit not found in your workspace.")
        if subject_id and int(topic_row["subject_id"]) != int(subject_id):
            raise HTTPException(
                status_code=400,
                detail="Selected chapter / unit does not belong to the selected subject.",
            )
        subject_id = subject_id or topic_row["subject_id"]
        if not subject_name and subject_id:
            cursor.execute("SELECT name FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?", (subject_id, sid, wid))
            s2 = cursor.fetchone()
            subject_name = s2["name"] if s2 else ""

    if stype == "document" and req.source_id:
        cursor.execute(
            "SELECT id, original_filename, extracted_text, summary, subject_id, topic_id, semester "
            "FROM documents WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (req.source_id, sid, wid),
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Selected document not found in your workspace.")
        document_id = row["id"]
        if not subject_id:
            subject_id = row["subject_id"]
        if not topic_id:
            topic_id = row["topic_id"]
        title = title or os.path.splitext(row["original_filename"])[0].replace("_", " ").strip()
        chapter_title = chapter_title or row["semester"] or (topic_row["title"] if topic_row else "Uploaded Documents")
        source_text = (row["extracted_text"] or row["summary"] or "").strip()

    elif stype == "memory" and req.source_id:
        cursor.execute(
            "SELECT id, title, content, summary, subject_id, topic_id, semester "
            "FROM memories WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (req.source_id, sid, wid),
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Selected memory note not found in your workspace.")
        memory_id = row["id"]
        if not subject_id:
            subject_id = row["subject_id"]
        if not topic_id:
            topic_id = row["topic_id"]
        title = title or row["title"]
        chapter_title = chapter_title or row["semester"] or (topic_row["title"] if topic_row else "Saved Notes")
        source_text = (row["content"] or row["summary"] or "").strip()

    elif stype == "topic" and (req.source_id or topic_id):
        effective_tid = req.source_id or topic_id
        cursor.execute(
            "SELECT id, title, notes, subject_id FROM topics WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (effective_tid, sid, wid),
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Selected chapter / unit not found in your workspace.")
        if subject_id and int(row["subject_id"]) != int(subject_id):
            raise HTTPException(status_code=400, detail="Selected chapter / unit does not belong to the selected subject.")
        topic_id = row["id"]
        subject_id = subject_id or row["subject_id"]
        title = title or row["title"]
        chapter_title = chapter_title or row["title"]
        source_text = f"{row['title']}. {row['notes'] or ''}".strip()

    else:
        # Subject & Chapter lesson creation (no pasted Study Notes textarea required!)
        if req.custom_text and req.custom_text.strip():
            source_text = req.custom_text.strip()
        parts = []
        if topic_row:
            chapter_title = chapter_title or topic_row["title"]
            title = title or topic_row["title"]
            if (topic_row["notes"] or "").strip():
                parts.append(topic_row["notes"].strip())
            # Pull any linked documents or memories for this chapter
            cursor.execute(
                "SELECT original_filename, summary, extracted_text FROM documents "
                "WHERE student_id = ? AND workspace_id = ? AND topic_id = ? ORDER BY id DESC LIMIT 3",
                (sid, wid, topic_row["id"]),
            )
            for doc in cursor.fetchall():
                txt = (doc["summary"] or doc["extracted_text"] or "").strip()
                if txt:
                    parts.append(f"From {doc['original_filename']}: {txt[:2000]}")
            cursor.execute(
                "SELECT title, summary, content FROM memories "
                "WHERE student_id = ? AND workspace_id = ? AND topic_id = ? ORDER BY id DESC LIMIT 4",
                (sid, wid, topic_row["id"]),
            )
            for mem in cursor.fetchall():
                txt = (mem["summary"] or mem["content"] or "").strip()
                if txt:
                    parts.append(f"{mem['title']}: {txt[:1500]}")
        elif subject_id:
            cursor.execute(
                "SELECT title, notes FROM topics WHERE student_id = ? AND workspace_id = ? AND subject_id = ? ORDER BY title ASC LIMIT 8",
                (sid, wid, subject_id),
            )
            sub_topics = cursor.fetchall()
            if sub_topics:
                parts.append("Key chapters: " + "; ".join(f"{r['title']}" + (f" ({(r['notes'] or '')[:140]})" if (r['notes'] or '').strip() else "") for r in sub_topics))

        if not source_text:
            if parts:
                source_text = f"{title or chapter_title or subject_name or 'Study Lesson'}.\n" + "\n\n".join(parts)
            elif chapter_title or subject_name or title:
                topic_label = chapter_title or title or subject_name
                ctx_subject = f" under {subject_name}" if subject_name and subject_name.lower() != topic_label.lower() else ""
                source_text = (
                    f"Academic revision lesson on {topic_label}{ctx_subject}. "
                    f"Cover core concepts, clear definitions, key principles, practical examples, and important exam-ready revision points."
                )

        title = title or chapter_title or (f"{subject_name} Revision" if subject_name else "Study Revision Lesson")
        chapter_title = chapter_title or subject_name or "General"

    if len(source_text.strip()) < 10:
        raise HTTPException(
            status_code=400,
            detail="Please select a Subject and Chapter / Unit (or a valid source item) to create a lesson.",
        )

    return {
        "title": title[:250],
        "chapter_title": chapter_title[:195],
        "subject_id": subject_id,
        "topic_id": topic_id,
        "document_id": document_id,
        "memory_id": memory_id,
        "source_text": source_text,
    }


@router.get("/capabilities")
def audio_capabilities(current_student: dict = Depends(get_current_student)):
    return {"status": "success", **get_audio_capabilities()}


@router.get("/recommendations")
def get_audio_recommendations(current_student: dict = Depends(get_current_student)):
    """
    Personalized audio revision recommendations derived from real workspace data:
    Revision Planner priority, ML forgetting probability, quiz scores, mistakes,
    days since last studied, and whether an audio lesson already exists.
    """
    sid, wid = current_student["id"], current_student["workspace_id"]
    plan = get_student_revision_plan(sid, workspace_id=wid)

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, title, subject_id, topic_id, play_count, last_played_at FROM audio_revisions WHERE student_id = ? AND workspace_id = ?",
        (sid, wid),
    )
    existing_audio = [dict(r) for r in cursor.fetchall()]
    cursor.execute("SELECT id, subject_id FROM topics WHERE student_id = ? AND workspace_id = ?", (sid, wid))
    topic_subject_map = {r["id"]: r["subject_id"] for r in cursor.fetchall()}
    conn.close()

    audio_by_topic = {}
    for a in existing_audio:
        if a.get("topic_id"):
            audio_by_topic.setdefault(a["topic_id"], []).append(a)

    recs = []
    for item in plan[:8]:
        tid = item.get("topic_id")
        existing = audio_by_topic.get(tid, [])
        reasons = []
        prob_pct = round(float(item.get("ml_forgetting_probability") or 0.0) * 100)
        if prob_pct >= 55:
            reasons.append(f"High forgetting risk ({prob_pct}%)")
        if item.get("days_elapsed") is not None and item["days_elapsed"] >= 4:
            reasons.append(f"{item['days_elapsed']:.0f} days since last study")
        if item.get("quiz_score") is not None and item["quiz_score"] < 70:
            reasons.append(f"Quiz score {item['quiz_score']:.0f}% needs review")
        if (item.get("mistakes_count") or 0) >= 2:
            reasons.append(f"{item['mistakes_count']} mistakes recorded")
        if not existing:
            reasons.append("No audio lesson yet")
        elif (existing[0].get("play_count") or 0) == 0:
            reasons.append("Audio lesson ready, not played yet")

        suggested_mode = (
            "important_points" if (item.get("mistakes_count") or 0) >= 2
            else ("detailed_lesson" if item.get("quiz_score") is not None and item["quiz_score"] < 60 else "quick_revision")
        )
        recs.append({
            "topic_id": tid,
            "subject_id": topic_subject_map.get(tid),
            "subject_name": item.get("subject_name") or "General",
            "subject_color": item.get("subject_color") or "#2563eb",
            "title": item.get("title"),
            "priority": item.get("priority"),
            "forgetting_probability_pct": prob_pct,
            "quiz_score": item.get("quiz_score"),
            "mistakes_count": int(item.get("mistakes_count") or 0),
            "days_elapsed": item.get("days_elapsed"),
            "existing_audio_id": existing[0]["id"] if existing else None,
            "suggested_mode": suggested_mode,
            "reasons": reasons or ["Keep reinforcing this topic regularly"],
        })

    return {"status": "success", "recommendations": recs}


@router.get("/sources")
def list_audio_sources(search: Optional[str] = "", current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    q = (search or "").strip().lower()
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT d.id, d.original_filename, d.file_ext, d.semester, d.summary, d.subject_id, d.topic_id, "
        "s.name as subject_name FROM documents d "
        "LEFT JOIN subjects s ON d.subject_id = s.id AND s.student_id = d.student_id AND s.workspace_id = d.workspace_id "
        "WHERE d.student_id = ? AND d.workspace_id = ? ORDER BY d.uploaded_at DESC, d.id DESC",
        (sid, wid),
    )
    docs = [dict(r) for r in cursor.fetchall()]

    cursor.execute(
        "SELECT m.id, m.title, m.memory_type, m.semester, m.summary, m.subject_id, m.topic_id, "
        "s.name as subject_name FROM memories m "
        "LEFT JOIN subjects s ON m.subject_id = s.id AND s.student_id = m.student_id AND s.workspace_id = m.workspace_id "
        "WHERE m.student_id = ? AND m.workspace_id = ? ORDER BY m.updated_at DESC, m.id DESC",
        (sid, wid),
    )
    mems = [dict(r) for r in cursor.fetchall()]

    cursor.execute(
        "SELECT t.id, t.title, t.difficulty, t.notes, t.subject_id, s.name as subject_name "
        "FROM topics t JOIN subjects s ON t.subject_id = s.id AND s.student_id = t.student_id AND s.workspace_id = t.workspace_id "
        "WHERE t.student_id = ? AND t.workspace_id = ? ORDER BY s.name ASC, t.title ASC",
        (sid, wid),
    )
    topics = [dict(r) for r in cursor.fetchall()]
    conn.close()

    if q:
        docs = [d for d in docs if q in (d["original_filename"] or "").lower() or q in (d["summary"] or "").lower()]
        mems = [m for m in mems if q in (m["title"] or "").lower() or q in (m["summary"] or "").lower()]
        topics = [t for t in topics if q in (t["title"] or "").lower() or q in (t["notes"] or "").lower()]

    return {"status": "success", "documents": docs, "memories": mems, "topics": topics}


@router.get("/library")
def list_audio_library(
    search: Optional[str] = "",
    subject_id: Optional[int] = None,
    chapter: Optional[str] = "",
    language: Optional[str] = "",
    revision_mode: Optional[str] = "",
    saved_only: Optional[bool] = False,
    recent_only: Optional[bool] = False,
    current_student: dict = Depends(get_current_student),
):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()

    query = """
    SELECT ar.*, s.name as subject_name, s.color as subject_color, t.title as topic_title
    FROM audio_revisions ar
    LEFT JOIN subjects s ON ar.subject_id = s.id AND s.student_id = ar.student_id AND s.workspace_id = ar.workspace_id
    LEFT JOIN topics t ON ar.topic_id = t.id AND t.student_id = ar.student_id AND t.workspace_id = ar.workspace_id
    WHERE ar.student_id = ? AND ar.workspace_id = ?
    """
    params: list = [sid, wid]

    if subject_id:
        query += " AND ar.subject_id = ?"
        params.append(subject_id)
    if chapter:
        query += " AND LOWER(ar.chapter_title) = LOWER(?)"
        params.append(chapter.strip())
    if language:
        query += " AND ar.language = ?"
        params.append(language.strip().lower())
    if revision_mode:
        query += " AND ar.revision_mode = ?"
        params.append(revision_mode.strip().lower())
    if saved_only:
        query += " AND ar.is_saved = 1"
    if recent_only:
        query += " AND ar.last_played_at IS NOT NULL"
    if search:
        like = f"%{search.strip()}%"
        query += " AND (ar.title LIKE ? OR ar.chapter_title LIKE ? OR ar.script_text LIKE ?)"
        params.extend([like, like, like])

    if recent_only:
        query += " ORDER BY ar.last_played_at DESC, ar.id DESC LIMIT 20"
    else:
        query += " ORDER BY ar.updated_at DESC, ar.id DESC"

    cursor.execute(query, params)
    items = [_serialize_audio(r) for r in cursor.fetchall()]

    cursor.execute(
        "SELECT COUNT(*) as total, "
        "SUM(CASE WHEN is_saved = 1 THEN 1 ELSE 0 END) as saved_count, "
        "COALESCE(SUM(duration_seconds), 0) as total_duration, "
        "COALESCE(SUM(play_count), 0) as total_plays "
        "FROM audio_revisions WHERE student_id = ? AND workspace_id = ?",
        (sid, wid),
    )
    stats_row = dict(cursor.fetchone() or {})
    conn.close()

    return {
        "status": "success",
        "items": items,
        "stats": {
            "total_audio": int(stats_row.get("total") or 0),
            "saved_count": int(stats_row.get("saved_count") or 0),
            "total_duration_seconds": round(float(stats_row.get("total_duration") or 0.0), 1),
            "total_plays": int(stats_row.get("total_plays") or 0),
        },
    }


@router.get("/chapters")
def list_audio_chapters(current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT ar.*, s.name as subject_name, s.color as subject_color, t.title as topic_title
    FROM audio_revisions ar
    LEFT JOIN subjects s ON ar.subject_id = s.id AND s.student_id = ar.student_id AND s.workspace_id = ar.workspace_id
    LEFT JOIN topics t ON ar.topic_id = t.id AND t.student_id = ar.student_id AND t.workspace_id = ar.workspace_id
    WHERE ar.student_id = ? AND ar.workspace_id = ?
    ORDER BY s.name ASC, ar.chapter_title ASC, ar.id DESC
    """, (sid, wid))
    rows = [_serialize_audio(r) for r in cursor.fetchall()]
    conn.close()

    groups: dict = {}
    for item in rows:
        key = f"{item['subject_name']}||{item['chapter_title'] or 'General'}"
        if key not in groups:
            groups[key] = {
                "subject_name": item["subject_name"],
                "subject_color": item["subject_color"],
                "chapter_title": item["chapter_title"] or "General",
                "items": [],
            }
        groups[key]["items"].append(item)

    return {"status": "success", "chapters": list(groups.values())}


@router.get("/history")
def list_playback_history(current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT h.id, h.audio_id, h.position_seconds, h.playback_speed, h.completed, h.played_at,
           ar.title, ar.chapter_title, ar.revision_mode, ar.language, ar.duration_seconds,
           COALESCE(s.name, 'General') as subject_name, COALESCE(s.color, '#2563eb') as subject_color
    FROM audio_playback_history h
    JOIN audio_revisions ar ON h.audio_id = ar.id AND ar.student_id = ? AND ar.workspace_id = ?
    LEFT JOIN subjects s ON ar.subject_id = s.id AND s.student_id = ? AND s.workspace_id = ?
    WHERE h.student_id = ? AND h.workspace_id = ?
    ORDER BY h.played_at DESC, h.id DESC
    LIMIT 50
    """, (sid, wid, sid, wid, sid, wid))
    history = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return {"status": "success", "history": history}


@router.post("/generate")
def generate_audio_revision(req: AudioGenerateRequest, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    mode = req.revision_mode if req.revision_mode in REVISION_MODES else "summary"
    tier = req.duration_tier if req.duration_tier in DURATION_TIERS else "medium"
    lang = req.language if req.language in LANGUAGE_REGISTRY else "en"
    lang_info = LANGUAGE_REGISTRY[lang]
    voice = req.voice_name if req.voice_name in {v["id"] for v in lang_info["voices"]} else lang_info["default_voice"]

    conn = get_db()
    cursor = conn.cursor()
    src = _resolve_source_content(cursor, sid, wid, req)

    content_hash = compute_audio_hash(src["source_text"], mode, tier, lang, voice)

    if not req.force_regenerate:
        cursor.execute("""
        SELECT ar.*, s.name as subject_name, s.color as subject_color, t.title as topic_title
        FROM audio_revisions ar
        LEFT JOIN subjects s ON ar.subject_id = s.id AND s.student_id = ar.student_id AND s.workspace_id = ar.workspace_id
        LEFT JOIN topics t ON ar.topic_id = t.id AND t.student_id = ar.student_id AND t.workspace_id = ar.workspace_id
        WHERE ar.student_id = ? AND ar.workspace_id = ? AND ar.content_hash = ?
        ORDER BY ar.id DESC LIMIT 1
        """, (sid, wid, content_hash))
        existing = cursor.fetchone()
        if existing:
            segs = _load_segments(cursor, existing["id"], sid, wid)
            conn.close()
            return {
                "status": "duplicate",
                "reused": True,
                "message": "Reused existing identical audio revision (no duplicate generation).",
                "audio": _serialize_audio(existing, include_script=True, bookmarks=[], segments=segs),
            }

    sections, ai_mode = generate_audio_sections(
        title=src["title"],
        source_text=src["source_text"],
        revision_mode=mode,
        duration_tier=tier,
        language=lang,
    )

    combined_script = "\n\n".join(
        f"{s['section_title']}\n{s['script_text']}" if len(sections) > 1 else s["script_text"]
        for s in sections
    )

    # Create parent lesson record first so completed segments are preserved safely even if a later one fails
    cursor.execute("""
    INSERT INTO audio_revisions (
        student_id, workspace_id, subject_id, topic_id, document_id, memory_id,
        chapter_title, title, revision_mode, duration_tier, language, voice_name,
        script_text, content_hash, audio_path, audio_mime, file_size, duration_seconds,
        tts_provider, ai_mode, is_saved, last_position_seconds, playback_speed, play_count
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 'audio/mpeg', 0, 0.0, 'browser-tts', ?, 0, 0.0, 1.0, 0)
    """, (
        sid, wid, src["subject_id"], src["topic_id"], src["document_id"], src["memory_id"],
        src["chapter_title"], src["title"], mode, tier, lang, voice,
        combined_script, content_hash, ai_mode,
    ))
    audio_id = cursor.lastrowid
    conn.commit()

    total_size = 0
    total_duration = 0.0
    first_audio_path = ""
    used_provider = "browser-tts"
    used_voice = voice
    done_count = 0
    fail_count = 0

    for idx, sec in enumerate(sections):
        sec_path, sec_provider, sec_voice, sec_size, sec_dur = "", "browser-tts", voice, 0, 0.0
        sec_status = "completed"
        sec_err = ""
        try:
            sec_path, sec_provider, sec_voice, sec_size, sec_dur = synthesize_speech_to_file(
                script_text=sec["script_text"],
                workspace_id=wid,
                student_id=sid,
                language=lang,
                voice_name=voice,
                revision_mode=mode,
            )
            done_count += 1
            total_size += sec_size
            total_duration += sec_dur
            used_provider = sec_provider
            used_voice = sec_voice
            if not first_audio_path:
                first_audio_path = sec_path
        except Exception as exc:
            sec_status = "failed"
            sec_err = str(exc)[:300]
            words = len((sec["script_text"] or "").split())
            sec_dur = round(max(2.0, (words / 148.0) * 60.0), 1)
            total_duration += sec_dur
            fail_count += 1

        cursor.execute("""
        INSERT INTO audio_segments (
            audio_id, student_id, workspace_id, segment_index, section_title,
            script_text, audio_path, file_size, duration_seconds, tts_provider,
            status, error_message, last_position_seconds
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0)
        """, (
            audio_id, sid, wid, idx, sec["section_title"][:250],
            sec["script_text"], sec_path, sec_size, sec_dur, sec_provider,
            sec_status, sec_err,
        ))
        conn.commit()

    cursor.execute("""
    UPDATE audio_revisions
    SET audio_path = ?, file_size = ?, duration_seconds = ?, tts_provider = ?, voice_name = ?, updated_at = CURRENT_TIMESTAMP
    WHERE id = ? AND student_id = ? AND workspace_id = ?
    """, (first_audio_path, total_size, round(total_duration, 1), used_provider, used_voice, audio_id, sid, wid))
    conn.commit()

    segs = _load_segments(cursor, audio_id, sid, wid)
    cursor.execute("""
    SELECT ar.*, s.name as subject_name, s.color as subject_color, t.title as topic_title
    FROM audio_revisions ar
    LEFT JOIN subjects s ON ar.subject_id = s.id AND s.student_id = ar.student_id AND s.workspace_id = ar.workspace_id
    LEFT JOIN topics t ON ar.topic_id = t.id AND t.student_id = ar.student_id AND t.workspace_id = ar.workspace_id
    WHERE ar.id = ? AND ar.student_id = ? AND ar.workspace_id = ?
    """, (audio_id, sid, wid))
    created = _serialize_audio(cursor.fetchone(), include_script=True, bookmarks=[], segments=segs)
    conn.close()

    if fail_count == 0:
        msg = f"Audio lesson completed ({len(segs)} section{'s' if len(segs) != 1 else ''}) via {used_provider} ({ai_mode})."
    elif done_count > 0:
        msg = f"Partial generation: {done_count} of {len(segs)} sections ready. You can play completed sections and retry failed ones."
    else:
        msg = "Server TTS generation failed for all sections. Retry failed sections or use browser speech playback."

    return {
        "status": "success" if fail_count == 0 else ("partial" if done_count > 0 else "failed"),
        "reused": False,
        "message": msg,
        "audio": created,
    }


@router.get("/{audio_id}")
def get_audio_detail(audio_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT ar.*, s.name as subject_name, s.color as subject_color, t.title as topic_title
    FROM audio_revisions ar
    LEFT JOIN subjects s ON ar.subject_id = s.id AND s.student_id = ar.student_id AND s.workspace_id = ar.workspace_id
    LEFT JOIN topics t ON ar.topic_id = t.id AND t.student_id = ar.student_id AND t.workspace_id = ar.workspace_id
    WHERE ar.id = ? AND ar.student_id = ? AND ar.workspace_id = ?
    """, (audio_id, sid, wid))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Audio revision not found.")

    cursor.execute("""
    SELECT id, position_seconds, label, note, created_at
    FROM audio_bookmarks
    WHERE audio_id = ? AND student_id = ? AND workspace_id = ?
    ORDER BY position_seconds ASC, id ASC
    """, (audio_id, sid, wid))
    bookmarks = [dict(b) for b in cursor.fetchall()]
    segs = _load_segments(cursor, audio_id, sid, wid)
    conn.close()

    return {"status": "success", "audio": _serialize_audio(row, include_script=True, bookmarks=bookmarks, segments=segs)}


@router.get("/{audio_id}/segments/{segment_id}/stream")
def stream_audio_segment(audio_id: int, segment_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT audio_path FROM audio_segments WHERE id = ? AND audio_id = ? AND student_id = ? AND workspace_id = ?",
        (segment_id, audio_id, sid, wid),
    )
    row = cursor.fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Audio segment not found.")

    audio_path = os.path.abspath(row["audio_path"] or "")
    allowed_dir = os.path.abspath(os.path.join(AUDIO_ROOT, f"ws_{wid}_student_{sid}"))
    if not audio_path or not audio_path.startswith(allowed_dir) or not os.path.isfile(audio_path):
        raise HTTPException(status_code=404, detail="Segment audio file unavailable.")
    return FileResponse(
        audio_path,
        media_type="audio/mpeg",
        headers={"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"},
    )


@router.post("/{audio_id}/segments/{segment_id}/retry")
def retry_audio_segment(audio_id: int, segment_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM audio_revisions WHERE id = ? AND student_id = ? AND workspace_id = ?",
        (audio_id, sid, wid),
    )
    parent = cursor.fetchone()
    if not parent:
        conn.close()
        raise HTTPException(status_code=404, detail="Audio lesson not found.")
    cursor.execute(
        "SELECT * FROM audio_segments WHERE id = ? AND audio_id = ? AND student_id = ? AND workspace_id = ?",
        (segment_id, audio_id, sid, wid),
    )
    seg = cursor.fetchone()
    if not seg:
        conn.close()
        raise HTTPException(status_code=404, detail="Audio segment not found.")

    try:
        sec_path, sec_provider, _sec_voice, sec_size, sec_dur = synthesize_speech_to_file(
            script_text=seg["script_text"],
            workspace_id=wid,
            student_id=sid,
            language=parent["language"],
            voice_name=parent["voice_name"],
            revision_mode=parent["revision_mode"],
        )
    except Exception as exc:
        cursor.execute(
            "UPDATE audio_segments SET status = 'failed', error_message = ? WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (str(exc)[:300], segment_id, sid, wid),
        )
        conn.commit()
        conn.close()
        raise HTTPException(status_code=502, detail=f"Segment retry failed: {exc}")

    cursor.execute(
        "UPDATE audio_segments SET audio_path = ?, file_size = ?, duration_seconds = ?, tts_provider = ?, status = 'completed', error_message = '' "
        "WHERE id = ? AND student_id = ? AND workspace_id = ?",
        (sec_path, sec_size, sec_dur, sec_provider, segment_id, sid, wid),
    )
    conn.commit()

    # Recalculate parent lesson totals
    segs = _load_segments(cursor, audio_id, sid, wid)
    total_size = sum(s["file_size"] for s in segs)
    total_dur = round(sum(s["duration_seconds"] for s in segs), 1)
    cursor.execute(
        "SELECT audio_path FROM audio_segments WHERE audio_id = ? AND student_id = ? AND workspace_id = ? AND status = 'completed' ORDER BY segment_index ASC LIMIT 1",
        (audio_id, sid, wid),
    )
    first_ok = cursor.fetchone()
    first_path = first_ok["audio_path"] if first_ok else (parent["audio_path"] or "")
    cursor.execute(
        "UPDATE audio_revisions SET audio_path = ?, file_size = ?, duration_seconds = ?, tts_provider = ?, updated_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND student_id = ? AND workspace_id = ?",
        (first_path, total_size, total_dur, sec_provider, audio_id, sid, wid),
    )
    conn.commit()
    conn.close()

    return {
        "status": "success",
        "message": f"Section '{seg['section_title']}' regenerated successfully.",
        "generation_status": _compute_generation_status(segs, bool(first_path)),
        "segments": segs,
    }


@router.post("/{audio_id}/segments/{segment_id}/progress")
def update_segment_progress(audio_id: int, segment_id: int, req: AudioProgressRequest, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    pos = max(0.0, float(req.position_seconds or 0.0))
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE audio_segments SET last_position_seconds = ? WHERE id = ? AND audio_id = ? AND student_id = ? AND workspace_id = ?",
        (pos, segment_id, audio_id, sid, wid),
    )
    conn.commit()
    conn.close()
    return {"status": "success", "segment_id": segment_id, "position_seconds": pos}


@router.get("/{audio_id}/stream")
def stream_audio_file(audio_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT title, audio_path, audio_mime FROM audio_revisions WHERE id = ? AND student_id = ? AND workspace_id = ?",
        (audio_id, sid, wid),
    )
    row = cursor.fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Audio revision not found.")

    audio_path = os.path.abspath(row["audio_path"] or "")
    allowed_dir = os.path.abspath(os.path.join(AUDIO_ROOT, f"ws_{wid}_student_{sid}"))
    if not audio_path or not audio_path.startswith(allowed_dir) or not os.path.isfile(audio_path):
        raise HTTPException(status_code=404, detail="Audio file is not stored on the server; use browser speech playback.")

    return FileResponse(
        audio_path,
        media_type=row["audio_mime"] or "audio/mpeg",
        headers={"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"},
    )


@router.post("/{audio_id}/regenerate")
def regenerate_audio_revision(
    audio_id: int,
    req: AudioRegenerateRequest,
    current_student: dict = Depends(get_current_student),
):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM audio_revisions WHERE id = ? AND student_id = ? AND workspace_id = ?",
        (audio_id, sid, wid),
    )
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Audio revision not found.")
    old = dict(row)

    source_text = old.get("script_text") or ""
    if old.get("document_id"):
        cursor.execute("SELECT extracted_text, summary FROM documents WHERE id = ? AND student_id = ? AND workspace_id = ?", (old["document_id"], sid, wid))
        dr = cursor.fetchone()
        if dr:
            source_text = (dr["extracted_text"] or dr["summary"] or source_text).strip()
    elif old.get("memory_id"):
        cursor.execute("SELECT content, summary FROM memories WHERE id = ? AND student_id = ? AND workspace_id = ?", (old["memory_id"], sid, wid))
        mr = cursor.fetchone()
        if mr:
            source_text = (mr["content"] or mr["summary"] or source_text).strip()

    mode = req.revision_mode if req.revision_mode in REVISION_MODES else old["revision_mode"]
    tier = req.duration_tier if req.duration_tier in DURATION_TIERS else old["duration_tier"]
    lang = req.language if req.language in LANGUAGE_REGISTRY else old["language"]
    lang_info = LANGUAGE_REGISTRY[lang]
    voice = req.voice_name if req.voice_name in {v["id"] for v in lang_info["voices"]} else lang_info["default_voice"]

    script_text, ai_mode = generate_audio_revision_script(old["title"], source_text, mode, tier, lang)
    new_hash = compute_audio_hash(source_text, mode, tier, lang, voice)

    old_path = old.get("audio_path") or ""
    try:
        audio_path, tts_provider, used_voice, file_size, duration_sec = synthesize_speech_to_file(
            script_text, wid, sid, lang, voice, mode
        )
    except Exception:
        audio_path, tts_provider, used_voice, file_size = "", "browser-tts", voice, 0
        duration_sec = round(max(2.0, (len(script_text.split()) / 148.0) * 60.0), 1)

    cursor.execute("""
    UPDATE audio_revisions
    SET revision_mode = ?, duration_tier = ?, language = ?, voice_name = ?,
        script_text = ?, content_hash = ?, audio_path = ?, file_size = ?,
        duration_seconds = ?, tts_provider = ?, ai_mode = ?,
        last_position_seconds = 0.0, updated_at = CURRENT_TIMESTAMP
    WHERE id = ? AND student_id = ? AND workspace_id = ?
    """, (mode, tier, lang, used_voice, script_text, new_hash, audio_path, file_size, duration_sec, tts_provider, ai_mode, audio_id, sid, wid))
    conn.commit()

    if old_path and old_path != audio_path and os.path.isfile(old_path):
        try:
            os.remove(old_path)
        except OSError:
            pass

    cursor.execute("""
    SELECT ar.*, s.name as subject_name, s.color as subject_color, t.title as topic_title
    FROM audio_revisions ar
    LEFT JOIN subjects s ON ar.subject_id = s.id AND s.student_id = ar.student_id AND s.workspace_id = ar.workspace_id
    LEFT JOIN topics t ON ar.topic_id = t.id AND t.student_id = ar.student_id AND t.workspace_id = ar.workspace_id
    WHERE ar.id = ? AND ar.student_id = ? AND ar.workspace_id = ?
    """, (audio_id, sid, wid))
    updated = _serialize_audio(cursor.fetchone(), include_script=True)
    conn.close()
    return {"status": "success", "message": "Audio revision regenerated successfully.", "audio": updated}


@router.post("/{audio_id}/save")
def toggle_save_audio(audio_id: int, req: AudioSaveToggleRequest, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT is_saved FROM audio_revisions WHERE id = ? AND student_id = ? AND workspace_id = ?", (audio_id, sid, wid))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Audio revision not found.")
    new_val = (1 if req.is_saved else 0) if req.is_saved is not None else (0 if row["is_saved"] else 1)
    cursor.execute(
        "UPDATE audio_revisions SET is_saved = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND student_id = ? AND workspace_id = ?",
        (new_val, audio_id, sid, wid),
    )
    conn.commit()
    conn.close()
    return {"status": "success", "is_saved": bool(new_val)}


@router.post("/{audio_id}/progress")
def update_audio_progress(audio_id: int, req: AudioProgressRequest, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    pos = max(0.0, float(req.position_seconds or 0.0))
    speed = max(0.5, min(2.5, float(req.playback_speed or 1.0)))

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, play_count FROM audio_revisions WHERE id = ? AND student_id = ? AND workspace_id = ?",
        (audio_id, sid, wid),
    )
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Audio revision not found.")

    if req.log_history:
        cursor.execute(
            "UPDATE audio_revisions SET last_position_seconds = ?, playback_speed = ?, "
            "play_count = play_count + 1, last_played_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (pos, speed, audio_id, sid, wid),
        )
        cursor.execute(
            "INSERT INTO audio_playback_history (audio_id, student_id, workspace_id, position_seconds, playback_speed, completed) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (audio_id, sid, wid, pos, speed, 1 if req.completed else 0),
        )
    else:
        cursor.execute(
            "UPDATE audio_revisions SET last_position_seconds = ?, playback_speed = ?, "
            "last_played_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (pos, speed, audio_id, sid, wid),
        )
    conn.commit()
    conn.close()
    return {"status": "success", "position_seconds": pos, "playback_speed": speed}


@router.post("/{audio_id}/bookmarks")
def create_audio_bookmark(audio_id: int, req: AudioBookmarkRequest, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    label = (req.label or "").strip()
    if not label:
        raise HTTPException(status_code=400, detail="Bookmark label is required.")
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM audio_revisions WHERE id = ? AND student_id = ? AND workspace_id = ?", (audio_id, sid, wid))
    if not cursor.fetchone():
        conn.close()
        raise HTTPException(status_code=404, detail="Audio revision not found.")
    cursor.execute(
        "INSERT INTO audio_bookmarks (audio_id, student_id, workspace_id, position_seconds, label, note) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (audio_id, sid, wid, max(0.0, float(req.position_seconds or 0.0)), label[:175], (req.note or "").strip()),
    )
    bid = cursor.lastrowid
    conn.commit()
    conn.close()
    return {
        "status": "success",
        "bookmark": {
            "id": bid,
            "audio_id": audio_id,
            "position_seconds": max(0.0, float(req.position_seconds or 0.0)),
            "label": label[:175],
            "note": (req.note or "").strip(),
        },
    }


@router.delete("/bookmarks/{bookmark_id}")
def delete_audio_bookmark(bookmark_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM audio_bookmarks WHERE id = ? AND student_id = ? AND workspace_id = ?", (bookmark_id, sid, wid))
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    if deleted == 0:
        raise HTTPException(status_code=404, detail="Bookmark not found.")
    return {"status": "success", "message": "Bookmark deleted."}


@router.delete("/{audio_id}")
def delete_audio_revision(audio_id: int, current_student: dict = Depends(get_current_student)):
    sid, wid = current_student["id"], current_student["workspace_id"]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT audio_path FROM audio_revisions WHERE id = ? AND student_id = ? AND workspace_id = ?", (audio_id, sid, wid))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Audio revision not found.")
    cursor.execute("SELECT audio_path FROM audio_segments WHERE audio_id = ? AND student_id = ? AND workspace_id = ?", (audio_id, sid, wid))
    seg_paths = [r["audio_path"] for r in cursor.fetchall() if r["audio_path"]]
    audio_path = row["audio_path"] or ""
    cursor.execute("DELETE FROM audio_revisions WHERE id = ? AND student_id = ? AND workspace_id = ?", (audio_id, sid, wid))
    conn.commit()
    conn.close()

    for p in set([audio_path] + seg_paths):
        if p and os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass
    return {"status": "success", "message": "Audio revision deleted."}
