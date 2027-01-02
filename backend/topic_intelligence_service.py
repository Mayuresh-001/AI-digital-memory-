"""
AI Topic Intelligence & Smart Gist Generator Service
====================================================
Reuses the project's existing Gemini integration (_call_gemini / _get_gemini_model)
and local vector embedding helpers (compute_embedding / cosine_similarity_vec) from
backend/memory_engine.py.

Core guarantees:
- Strictly workspace-isolated source retrieval (student_id + workspace_id).
- Source-first grounding: uploaded PDFs/PPTX/DOCX/TXT, saved memories, and syllabus
  topics are retrieved first and cited by filename/title and page/section.
- Honest labeling: distinguishes source_supported, syllabus_based, and ai_suggestion;
  never invents exam trends or question frequencies.
- Never fabricates fake AI output when GEMINI_API_KEY is missing or the API fails.
"""

import json
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .memory_engine import (
    STOPWORDS,
    _call_gemini,
    _get_gemini_model,
    compute_embedding,
    cosine_similarity_vec,
)

VALID_LENGTHS = {"short", "medium", "detailed"}
VALID_FOLLOWUPS = {
    "simpler",
    "example",
    "diagram",
    "questions",
    "mcqs",
    "flashcards",
    "exam_answer",
}
VALID_BASIS = {"source_supported", "syllabus_based", "ai_suggestion"}


EXTRA_GENERIC_TOKENS = {
    "important", "overview", "details", "detail", "types", "type", "difference",
    "differences", "between", "advantage", "advantages", "disadvantage",
    "disadvantages", "syllabus", "exam", "exams", "gist", "introduction",
    "basics", "basic", "meaning", "define", "definition", "definitions",
    "example", "examples", "application", "applications", "working", "works",
    "work", "short", "medium", "detailed", "notes", "note", "revision",
    "revise", "prepare", "preparation", "key", "main", "core", "major",
}


def _tokenize_meaningful(text: str) -> set:
    tokens = re.findall(r"\b[a-zA-Z0-9]{2,}\b", (text or "").lower())
    return {t for t in tokens if t not in STOPWORDS and t not in EXTRA_GENERIC_TOKENS}


def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    """Parse a JSON object from Gemini output, tolerating fenced wrappers & stray math backslashes."""
    if not raw_text:
        return None
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    def _try_parse(s: str) -> Optional[Dict[str, Any]]:
        try:
            parsed = json.loads(s, strict=False)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        # Fix invalid JSON escapes such as LaTeX \sqrt, \mu, \alpha, \sigma
        fixed = re.sub(r'(?<!\\)\\(?!["\\/bfnrtu])', r'\\\\', s)
        try:
            parsed = json.loads(fixed, strict=False)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return None

    res = _try_parse(cleaned)
    if res is not None:
        return res
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        return _try_parse(cleaned[start : end + 1])
    return None


def _as_str_list(val: Any, max_items: Optional[int] = 12) -> List[str]:
    if not isinstance(val, list):
        return []
    out = []
    for item in val:
        s = str(item or "").strip()
        if s:
            out.append(s)
        if max_items is not None and len(out) >= max_items:
            break
    return out


def _normalize_important_points(raw: Any, fallback_defs=None, fallback_formulas=None, fallback_concepts=None, fallback_key_points=None) -> Dict[str, Any]:
    """Normalize dynamic Important Points structure without imposing arbitrary item limits."""
    src = raw if isinstance(raw, dict) else {}

    def _pair_list(items: Any, title_keys: Tuple[str, ...], body_keys: Tuple[str, ...]) -> List[Dict[str, str]]:
        out = []
        if not isinstance(items, list):
            return out
        for it in items:
            if isinstance(it, dict):
                t = ""
                for k in title_keys:
                    if str(it.get(k) or "").strip():
                        t = str(it.get(k)).strip()
                        break
                b = ""
                for k in body_keys:
                    if str(it.get(k) or "").strip():
                        b = str(it.get(k)).strip()
                        break
                if t or b:
                    out.append({"title": t, "explanation": b})
            elif isinstance(it, str) and it.strip():
                out.append({"title": "", "explanation": it.strip()})
        return out

    key_concepts = _pair_list(src.get("key_concepts"), ("title", "name", "concept"), ("explanation", "description", "detail"))
    if not key_concepts and fallback_concepts:
        key_concepts = [
            {"title": c.get("name", ""), "explanation": c.get("description") or c.get("reason") or ""}
            for c in fallback_concepts
            if c.get("name")
        ]

    important_definitions = []
    raw_defs = src.get("important_definitions") if isinstance(src.get("important_definitions"), list) else []
    for d in raw_defs:
        if isinstance(d, dict) and str(d.get("term") or "").strip():
            important_definitions.append({
                "term": str(d.get("term")).strip(),
                "definition": str(d.get("definition") or d.get("explanation") or "").strip(),
            })
    if not important_definitions and fallback_defs:
        important_definitions = [
            {"term": d.get("term", ""), "definition": d.get("definition", "")}
            for d in fallback_defs
            if d.get("term")
        ]

    important_formulas = []
    raw_forms = src.get("important_formulas") if isinstance(src.get("important_formulas"), list) else []
    for f in raw_forms:
        if isinstance(f, dict) and str(f.get("formula") or "").strip():
            important_formulas.append({
                "name": str(f.get("name") or "Formula").strip(),
                "formula": str(f.get("formula")).strip(),
                "explanation": str(f.get("explanation") or f.get("meaning") or "").strip(),
            })
    if not important_formulas and fallback_formulas:
        important_formulas = [
            {
                "name": f.get("name", "Formula"),
                "formula": f.get("formula", ""),
                "explanation": f.get("meaning", "") + (f" ({f.get('variables')})" if f.get("variables") else ""),
            }
            for f in fallback_formulas
            if f.get("formula")
        ]

    important_differences = []
    raw_diffs = src.get("important_differences") if isinstance(src.get("important_differences"), list) else []
    for df in raw_diffs:
        if isinstance(df, dict):
            a = str(df.get("topic_a") or df.get("item_a") or "").strip()
            b = str(df.get("topic_b") or df.get("item_b") or "").strip()
            diff_txt = str(df.get("difference") or df.get("explanation") or "").strip()
            if (a or b) and diff_txt:
                important_differences.append({"topic_a": a, "topic_b": b, "difference": diff_txt})
        elif isinstance(df, str) and df.strip():
            important_differences.append({"topic_a": "", "topic_b": "", "difference": df.strip()})

    exam_oriented_points = _as_str_list(src.get("exam_oriented_points"), max_items=None)
    if not exam_oriented_points and fallback_key_points:
        exam_oriented_points = list(fallback_key_points)

    must_remember_topics = _as_str_list(src.get("must_remember_topics"), max_items=None)
    common_mistakes = _as_str_list(src.get("common_mistakes"), max_items=None)
    practical_applications = _as_str_list(src.get("practical_applications"), max_items=None)

    return {
        "key_concepts": key_concepts,
        "important_definitions": important_definitions,
        "important_formulas": important_formulas,
        "exam_oriented_points": exam_oriented_points,
        "must_remember_topics": must_remember_topics,
        "important_differences": important_differences,
        "common_mistakes": common_mistakes,
        "practical_applications": practical_applications,
    }


def retrieve_student_sources(
    cursor,
    student_id: int,
    workspace_id: int,
    query: str,
    subject_id: Optional[int] = None,
    limit: int = 8,
) -> Dict[str, Any]:
    """
    Search strictly inside the authenticated student's workspace for relevant
    uploaded documents/chunks, saved memories, and syllabus topics.
    Uses MySQL- and SQLite-compatible queries (no GROUP_CONCAT separator quirk).
    """
    q_vec = compute_embedding(query)
    q_tokens = _tokenize_meaningful(query)
    candidates: List[Dict[str, Any]] = []

    # Optional subject context + syllabus topics
    subject_info = None
    syllabus_topics: List[Dict[str, Any]] = []
    if subject_id:
        cursor.execute(
            "SELECT id, name, code, description FROM subjects WHERE id = ? AND student_id = ? AND workspace_id = ?",
            (subject_id, student_id, workspace_id),
        )
        srow = cursor.fetchone()
        if srow:
            subject_info = dict(srow)
            cursor.execute(
                "SELECT id, title, difficulty, notes FROM topics WHERE subject_id = ? AND student_id = ? AND workspace_id = ? ORDER BY title ASC",
                (subject_id, student_id, workspace_id),
            )
            syllabus_topics = [dict(r) for r in cursor.fetchall()]

    # 1. Document chunks (preserves page/slide/chunk label!)
    doc_sql = """
    SELECT mc.id AS chunk_id, mc.chunk_label, mc.content, mc.document_id,
           d.original_filename, d.subject_id, d.semester,
           s.name AS subject_name
    FROM memory_chunks mc
    JOIN documents d ON mc.document_id = d.id AND d.student_id = ? AND d.workspace_id = ?
    LEFT JOIN subjects s ON d.subject_id = s.id AND s.student_id = ? AND s.workspace_id = ?
    WHERE mc.student_id = ? AND mc.workspace_id = ?
    """
    doc_params: List[Any] = [student_id, workspace_id, student_id, workspace_id, student_id, workspace_id]
    if subject_id:
        doc_sql += " AND (d.subject_id = ? OR d.subject_id IS NULL)"
        doc_params.append(subject_id)
    doc_sql += " ORDER BY mc.id DESC LIMIT 250"
    cursor.execute(doc_sql, doc_params)

    for r in cursor.fetchall():
        d = dict(r)
        text = (d.get("content") or "").strip()
        if not text:
            continue
        hay = f"{d.get('original_filename','')} {d.get('subject_name','')} {text}".lower()
        overlap = sum(1 for tok in q_tokens if tok in hay)
        sim = cosine_similarity_vec(q_vec, compute_embedding(f"{d.get('original_filename','')} {text[:1200]}"))
        if overlap:
            sim = min(0.99, sim + min(0.32, overlap * 0.11))
        if (overlap >= 1 and sim >= 0.30) or (overlap >= 2 and sim >= 0.25) or sim >= 0.50:
            candidates.append({
                "source_type": "document",
                "source_id": d["document_id"],
                "title": d["original_filename"],
                "filename": d["original_filename"],
                "section_label": d.get("chunk_label") or "Document Section",
                "subject_name": d.get("subject_name") or "General",
                "subject_id": d.get("subject_id"),
                "excerpt": text[:900],
                "relevance_score": round(float(sim), 3),
                "keyword_hits": overlap,
            })

    # Fallback: check documents directly when no chunks exist for a doc
    if not candidates:
        cursor.execute(
            """
            SELECT d.id, d.original_filename, d.summary, d.extracted_text, d.subject_id, s.name AS subject_name
            FROM documents d
            LEFT JOIN subjects s ON d.subject_id = s.id AND s.student_id = ? AND s.workspace_id = ?
            WHERE d.student_id = ? AND d.workspace_id = ?
            ORDER BY d.id DESC LIMIT 80
            """,
            (student_id, workspace_id, student_id, workspace_id),
        )
        for r in cursor.fetchall():
            d = dict(r)
            text = (d.get("extracted_text") or d.get("summary") or "").strip()
            if not text:
                continue
            hay = f"{d.get('original_filename','')} {d.get('subject_name','')} {text[:3000]}".lower()
            overlap = sum(1 for tok in q_tokens if tok in hay)
            sim = cosine_similarity_vec(q_vec, compute_embedding(f"{d.get('original_filename','')} {text[:1500]}"))
            if overlap:
                sim = min(0.99, sim + min(0.30, overlap * 0.10))
            if (overlap >= 1 and sim >= 0.30) or (overlap >= 2 and sim >= 0.25) or sim >= 0.50:
                candidates.append({
                    "source_type": "document",
                    "source_id": d["id"],
                    "title": d["original_filename"],
                    "filename": d["original_filename"],
                    "section_label": "Uploaded Document",
                    "subject_name": d.get("subject_name") or "General",
                    "subject_id": d.get("subject_id"),
                    "excerpt": text[:900],
                    "relevance_score": round(float(sim), 3),
                    "keyword_hits": overlap,
                })

    # 2. Saved Digital Memories
    mem_sql = """
    SELECT m.id, m.title, m.content, m.summary, m.memory_type, m.subject_id, m.study_date,
           s.name AS subject_name
    FROM memories m
    LEFT JOIN subjects s ON m.subject_id = s.id AND s.student_id = ? AND s.workspace_id = ?
    WHERE m.student_id = ? AND m.workspace_id = ?
    """
    mem_params: List[Any] = [student_id, workspace_id, student_id, workspace_id]
    if subject_id:
        mem_sql += " AND (m.subject_id = ? OR m.subject_id IS NULL)"
        mem_params.append(subject_id)
    mem_sql += " ORDER BY m.id DESC LIMIT 120"
    cursor.execute(mem_sql, mem_params)

    for r in cursor.fetchall():
        d = dict(r)
        text = (d.get("content") or d.get("summary") or "").strip()
        if not text:
            continue
        hay = f"{d.get('title','')} {d.get('subject_name','')} {text[:2000]}".lower()
        overlap = sum(1 for tok in q_tokens if tok in hay)
        sim = cosine_similarity_vec(q_vec, compute_embedding(f"{d.get('title','')} {text[:1200]}"))
        if overlap:
            sim = min(0.99, sim + min(0.32, overlap * 0.11))
        if (overlap >= 1 and sim >= 0.30) or (overlap >= 2 and sim >= 0.25) or sim >= 0.50:
            candidates.append({
                "source_type": "memory",
                "source_id": d["id"],
                "title": d["title"],
                "filename": "",
                "section_label": f"Digital Memory ({d.get('memory_type') or 'Notes'})",
                "subject_name": d.get("subject_name") or "General",
                "subject_id": d.get("subject_id"),
                "excerpt": text[:900],
                "relevance_score": round(float(sim), 3),
                "keyword_hits": overlap,
            })

    # 3. Syllabus Topics & Notes
    top_sql = """
    SELECT t.id, t.title, t.difficulty, t.notes, t.subject_id, s.name AS subject_name
    FROM topics t
    JOIN subjects s ON t.subject_id = s.id AND s.student_id = ? AND s.workspace_id = ?
    WHERE t.student_id = ? AND t.workspace_id = ?
    """
    top_params: List[Any] = [student_id, workspace_id, student_id, workspace_id]
    if subject_id:
        top_sql += " AND t.subject_id = ?"
        top_params.append(subject_id)
    top_sql += " ORDER BY t.id DESC LIMIT 120"
    cursor.execute(top_sql, top_params)

    for r in cursor.fetchall():
        d = dict(r)
        notes = (d.get("notes") or "").strip()
        hay = f"{d.get('title','')} {d.get('subject_name','')} {notes}".lower()
        overlap = sum(1 for tok in q_tokens if tok in hay)
        sim = cosine_similarity_vec(q_vec, compute_embedding(f"{d.get('title','')} {d.get('subject_name','')} {notes[:800]}"))
        if overlap:
            sim = min(0.99, sim + min(0.32, overlap * 0.12))
        if (overlap >= 1 and sim >= 0.32) or (overlap >= 2 and sim >= 0.26) or sim >= 0.52:
            excerpt = notes[:800] if notes else f"Syllabus topic '{d['title']}' under {d['subject_name']} (Difficulty: {d.get('difficulty') or 'Medium'})."
            candidates.append({
                "source_type": "topic",
                "source_id": d["id"],
                "title": d["title"],
                "filename": "",
                "section_label": f"Syllabus Topic ({d.get('subject_name') or 'Subject'})",
                "subject_name": d.get("subject_name") or "General",
                "subject_id": d.get("subject_id"),
                "excerpt": excerpt,
                "relevance_score": round(float(sim), 3),
                "keyword_hits": overlap,
            })

    # Rank and deduplicate per (source_type, source_id, section_label)
    candidates.sort(key=lambda c: (-c["relevance_score"], -c["keyword_hits"]))
    seen = set()
    selected = []
    for c in candidates:
        key = (c["source_type"], c["source_id"], c["section_label"])
        if key in seen:
            continue
        seen.add(key)
        c["citation_tag"] = f"Source {len(selected) + 1}"
        selected.append(c)
        if len(selected) >= limit:
            break

    return {
        "sources": selected,
        "subject_info": subject_info,
        "syllabus_topics": syllabus_topics,
    }


def _format_sources_for_prompt(sources: List[Dict[str, Any]]) -> str:
    if not sources:
        return "NO RELEVANT STUDENT SOURCES FOUND."
    blocks = []
    for s in sources:
        blocks.append(
            f"[{s['citation_tag']}] {s['source_type'].upper()} | Title: {s['title']} | "
            f"Location: {s['section_label']} | Subject: {s['subject_name']}\n"
            f"Excerpt:\n{s['excerpt']}"
        )
    return "\n\n---\n\n".join(blocks)


def _normalize_concepts(raw: Any) -> List[Dict[str, str]]:
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw[:12]:
        if isinstance(item, str):
            out.append({
                "name": item.strip(),
                "importance_basis": "ai_suggestion",
                "reason": "Recommended core concept for understanding this topic.",
                "description": "",
            })
        elif isinstance(item, dict):
            name = str(item.get("name") or item.get("title") or "").strip()
            if not name:
                continue
            basis = str(item.get("importance_basis") or "ai_suggestion").strip().lower()
            if basis not in VALID_BASIS:
                basis = "ai_suggestion"
            out.append({
                "name": name,
                "importance_basis": basis,
                "reason": str(item.get("reason") or "").strip(),
                "description": str(item.get("description") or "").strip(),
            })
    return out


def generate_topic_intelligence(
    query: str,
    length: str,
    sources: List[Dict[str, Any]],
    subject_info: Optional[Dict[str, Any]] = None,
    syllabus_topics: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Generate structured Topic Intelligence & Smart Gist via real Gemini API.
    Returns (result_dict, error_message). Never fabricates fake AI output.
    """
    clean_len = (length or "medium").strip().lower()
    if clean_len not in VALID_LENGTHS:
        clean_len = "medium"

    length_guidance = {
        "short": "Keep the explanation crisp and concise (approx. 1-2 short paragraphs, 3-4 concepts, compact revision bullets).",
        "medium": "Provide a balanced, student-friendly explanation (approx. 3-4 clear paragraphs, 4-6 concepts, worked examples, key points).",
        "detailed": "Provide a thorough, in-depth university-level explanation with clear headings/paragraphs, nuanced mechanisms, multiple examples, formulas with every variable explained, advantages/disadvantages, prerequisites, and deep revision notes.",
    }[clean_len]

    subject_ctx = ""
    if subject_info:
        subject_ctx = f"Selected Subject: {subject_info.get('name')} ({subject_info.get('code') or 'No code'}) — {subject_info.get('description') or ''}"
    if syllabus_topics:
        titles = ", ".join(t["title"] for t in syllabus_topics[:25])
        subject_ctx += f"\nStudent's Syllabus Topics in this Subject: {titles}"

    has_sources = len(sources) > 0
    sources_text = _format_sources_for_prompt(sources)

    prompt = f"""You are an honest, accurate Academic AI Topic Intelligence assistant for university students.

STUDENT REQUEST:
"{query}"

EXPLANATION LENGTH: {clean_len.upper()} — {length_guidance}

{subject_ctx}

STUDENT'S RETRIEVED MATERIALS (Documents, Notes, Digital Memories, Syllabus Topics):
{sources_text}

STRICT RULES:
1. SOURCE GROUNDING:
   - If relevant student materials are provided above, base your explanation on them FIRST, preserve their terminology and organization, and cite them inline like [Source 1], [Source 2].
   - If the student asks for something NOT covered inside their provided materials, explicitly state that in "source_coverage_note" and distinguish what came from general AI knowledge.
   - If NO relevant student sources were found, set "source_mode": "general_knowledge" and state honestly in "source_coverage_note" that no matching student file/note was found, so general academic knowledge is used.
2. HONEST IMPORTANCE CLASSIFICATION (CRITICAL):
   - NEVER invent exam trends, question frequencies, past-paper counts, or fake exam weightages (e.g., never say "asked 7 times in exams" or "90% chance on finals").
   - For every item in "important_concepts", set "importance_basis" to exactly ONE of:
     * "source_supported" — only if explicitly emphasized in the retrieved student materials above
     * "syllabus_based" — only if present in the student's syllabus topic list above
     * "ai_suggestion" — general academic study suggestion
3. ACCURACY, IMPORTANT POINTS & COMPLETENESS:
   - Include formulas ONLY when mathematically/technically applicable (otherwise return []).
   - Include advantages and disadvantages ONLY where genuinely relevant (otherwise return []).
   - Generate a dedicated, comprehensive "important_points" section dynamically tailored to this exact topic (NOT a fixed template, NO repetitive points, NO bare keywords — give sufficient student-friendly explanation for every point).
   - Adapt the number of items in each "important_points" category naturally to the topic's complexity: do NOT stop at a single item when a topic has multiple genuine concepts, definitions, formulas, differences, common mistakes, or applications — include all genuinely important points without arbitrary caps, and leave only irrelevant categories as [].
   - Write math formulas using plain readable symbols (no LaTeX backslashes like \\sqrt or \\alpha; write sqrt(n), alpha, mu_0, sigma).
   - Respond ONLY with a valid raw JSON object matching this exact schema (no markdown fences, no extra text before/after):

{{
  "title": "Clean concise topic title",
  "detected_intent": "explain | overview | gist | study_plan | compare",
  "source_mode": "source_based | hybrid | general_knowledge",
  "source_coverage_note": "1-2 honest sentences explaining what came from student materials vs general knowledge",
  "short_gist": "2-4 crisp sentences summarizing the entire topic",
  "explanation": "Student-friendly explanation matching requested length ({clean_len}). Use clear paragraphs separated by blank lines.",
  "important_concepts": [
    {{
      "name": "Concept name",
      "importance_basis": "source_supported | syllabus_based | ai_suggestion",
      "reason": "Short honest reason why it matters (NO fake exam frequency)",
      "description": "1-2 sentence explanation"
    }}
  ],
  "subtopics": ["Subtopic 1", "Subtopic 2"],
  "definitions": [
    {{
      "term": "Key term",
      "definition": "Clear accurate definition",
      "source_ref": "[Source 1] or General knowledge"
    }}
  ],
  "formulas": [
    {{
      "name": "Formula name",
      "formula": "Plain readable formula e.g. z = (x_bar - mu_0) / (s / sqrt(n))",
      "meaning": "What this formula computes",
      "variables": "Short breakdown of variables"
    }}
  ],
  "examples": [
    {{
      "title": "Example / application title",
      "content": "Concrete step-by-step example or real-world use case"
    }}
  ],
  "advantages": ["Advantage 1"],
  "disadvantages": ["Disadvantage 1"],
  "key_points": ["Key takeaway 1", "Key takeaway 2"],
  "quick_revision_notes": ["Ultra-short revision bullet 1", "Ultra-short revision bullet 2"],
  "prerequisites": ["Prerequisite concept 1"],
  "related_topics": [
    {{
      "topic": "Related topic name",
      "connection": "How it connects to this topic"
    }}
  ],
  "study_priority_notes": [
    "Honest revision suggestion labeled as source-based, syllabus-based, or AI suggestion"
  ],
  "important_points": {{
    "key_concepts": [
      {{
        "title": "Core concept name",
        "explanation": "Clear student-friendly explanation of why it works and matters"
      }}
    ],
    "important_definitions": [
      {{
        "term": "Essential term",
        "definition": "Clear accurate definition in simple language"
      }}
    ],
    "important_formulas": [
      {{
        "name": "Formula name",
        "formula": "Readable formula (omit list if not applicable)",
        "explanation": "What the formula computes and meaning of each variable"
      }}
    ],
    "exam_oriented_points": [
      "Full clear sentence explaining an exam-relevant fact or rule (NO fake frequency counts)"
    ],
    "must_remember_topics": [
      "Concept worth revising regularly, with a short reason explaining why"
    ],
    "important_differences": [
      {{
        "topic_a": "Concept A",
        "topic_b": "Concept B",
        "difference": "Clear comparison explaining how they differ and when each applies"
      }}
    ],
    "common_mistakes": [
      "Specific misconception/mistake students make and the correct understanding"
    ],
    "practical_applications": [
      "Real-world application with brief clear explanation"
    ]
  }}
}}"""

    parsed = None
    last_err = None
    for _attempt in range(2):
        raw, err = _call_gemini(prompt, timeout_ms=55000, json_mode=True)
        if err or not raw:
            last_err = err or "Gemini API did not return a response."
            continue
        parsed = _extract_json_object(raw)
        if parsed:
            break
        last_err = "AI returned an unexpected format instead of structured JSON. Please try again."

    if not parsed:
        # Honest parse failure fallback — never fabricate dummy fields
        return None, last_err or "AI returned an unexpected format instead of structured JSON. Please try again."

    # Normalize & guard source_mode honestly
    mode = str(parsed.get("source_mode") or "").strip().lower()
    if not has_sources:
        mode = "general_knowledge"
    elif mode not in ("source_based", "hybrid", "general_knowledge"):
        mode = "hybrid"

    concepts = _normalize_concepts(parsed.get("important_concepts"))
    if not has_sources:
        # Enforce honesty: if no student source was retrieved, nothing can be source_supported
        for c in concepts:
            if c["importance_basis"] == "source_supported":
                c["importance_basis"] = "ai_suggestion"

    definitions = []
    for df in (parsed.get("definitions") if isinstance(parsed.get("definitions"), list) else [])[:10]:
        if isinstance(df, dict) and str(df.get("term") or "").strip():
            definitions.append({
                "term": str(df.get("term")).strip(),
                "definition": str(df.get("definition") or "").strip(),
                "source_ref": str(df.get("source_ref") or ("General knowledge" if not has_sources else "Student sources")).strip(),
            })

    formulas = []
    for fm in (parsed.get("formulas") if isinstance(parsed.get("formulas"), list) else [])[:10]:
        if isinstance(fm, dict) and str(fm.get("formula") or "").strip():
            formulas.append({
                "name": str(fm.get("name") or "Formula").strip(),
                "formula": str(fm.get("formula")).strip(),
                "meaning": str(fm.get("meaning") or "").strip(),
                "variables": str(fm.get("variables") or "").strip(),
            })

    examples = []
    for ex in (parsed.get("examples") if isinstance(parsed.get("examples"), list) else [])[:6]:
        if isinstance(ex, dict) and str(ex.get("content") or "").strip():
            examples.append({
                "title": str(ex.get("title") or "Example").strip(),
                "content": str(ex.get("content")).strip(),
            })
        elif isinstance(ex, str) and ex.strip():
            examples.append({"title": "Example", "content": ex.strip()})

    related = []
    for rt in (parsed.get("related_topics") if isinstance(parsed.get("related_topics"), list) else [])[:8]:
        if isinstance(rt, dict) and str(rt.get("topic") or "").strip():
            related.append({
                "topic": str(rt.get("topic")).strip(),
                "connection": str(rt.get("connection") or "").strip(),
            })
        elif isinstance(rt, str) and rt.strip():
            related.append({"topic": rt.strip(), "connection": ""})

    key_points_list = _as_str_list(parsed.get("key_points"), max_items=None)
    important_points = _normalize_important_points(
        parsed.get("important_points"),
        fallback_defs=definitions,
        fallback_formulas=formulas,
        fallback_concepts=concepts,
        fallback_key_points=key_points_list,
    )

    return {
        "title": str(parsed.get("title") or query).strip()[:180],
        "query": query.strip(),
        "detected_intent": str(parsed.get("detected_intent") or "explain").strip().lower(),
        "explanation_length": clean_len,
        "source_mode": mode,
        "source_coverage_note": str(parsed.get("source_coverage_note") or (
            "No matching uploaded documents or saved memories were found; generated using general AI academic knowledge."
            if not has_sources
            else f"Grounded using {len(sources)} matching item(s) from your personal workspace."
        )).strip(),
        "short_gist": str(parsed.get("short_gist") or "").strip(),
        "explanation": str(parsed.get("explanation") or "").strip(),
        "important_concepts": concepts,
        "subtopics": _as_str_list(parsed.get("subtopics"), max_items=None),
        "definitions": definitions,
        "formulas": formulas,
        "examples": examples,
        "advantages": _as_str_list(parsed.get("advantages"), max_items=None),
        "disadvantages": _as_str_list(parsed.get("disadvantages"), max_items=None),
        "key_points": key_points_list,
        "quick_revision_notes": _as_str_list(parsed.get("quick_revision_notes"), max_items=None),
        "prerequisites": _as_str_list(parsed.get("prerequisites"), max_items=None),
        "related_topics": related,
        "study_priority_notes": _as_str_list(parsed.get("study_priority_notes"), max_items=None),
        "important_points": important_points,
        "sources": sources,
        "subject_info": subject_info,
        "ai_model": _get_gemini_model(),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }, None


def generate_followup_action(
    action: str,
    topic_title: str,
    topic_context: str,
    sources: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Generate follow-up learning artifacts for the current topic using real Gemini API.
    """
    act = (action or "").strip().lower()
    if act not in VALID_FOLLOWUPS:
        return None, f"Unsupported follow-up action: {action}"

    src_block = _format_sources_for_prompt(sources or [])
    base_ctx = (
        f"TOPIC: {topic_title}\n"
        f"CURRENT EXPLANATION CONTEXT:\n{(topic_context or '')[:3200]}\n\n"
        f"RETRIEVED STUDENT SOURCES:\n{src_block[:3000]}\n\n"
        "Stay factually accurate, student-friendly, and do NOT invent exam frequencies or fake statistics."
    )

    if act in ("mcqs", "flashcards", "questions"):
        if act == "mcqs":
            instruction = """Create exactly 5 high-quality conceptual MCQs on this topic.
Return ONLY raw JSON (no markdown fences):
{
  "title": "Practice MCQs",
  "mcqs": [
    {
      "question_text": "...",
      "option_a": "...",
      "option_b": "...",
      "option_c": "...",
      "option_d": "...",
      "correct_option": "A",
      "explanation": "Why this option is right"
    }
  ]
}"""
        elif act == "flashcards":
            instruction = """Create 6 concise active-recall flashcards on this topic.
Return ONLY raw JSON (no markdown fences):
{
  "title": "Active-Recall Flashcards",
  "flashcards": [
    {
      "front": "Clear question or term",
      "back": "Concise accurate answer",
      "hint": "Optional memory hook"
    }
  ]
}"""
        else:
            instruction = """Create 6 important study questions (mix of short-answer, conceptual, and application).
Do NOT invent exam years or frequency counts.
Return ONLY raw JSON (no markdown fences):
{
  "title": "Important Study Questions",
  "questions": [
    {
      "question": "...",
      "type": "Short Answer | Conceptual | Analytical | Application",
      "hint": "Key points a strong answer should cover"
    }
  ]
}"""
        raw, err = _call_gemini(f"{base_ctx}\n\n{instruction}", timeout_ms=40000, json_mode=True)
        if err or not raw:
            return None, err or "Gemini API did not return a response."
        parsed = _extract_json_object(raw)
        if not parsed:
            return None, "AI returned an unexpected format. Please try again."
        return {
            "action": act,
            "topic_title": topic_title,
            "ai_model": _get_gemini_model(),
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "data": parsed,
        }, None

    text_prompts = {
        "simpler": "Re-explain this topic much more simply as if teaching a complete beginner. Use an everyday analogy, plain language, and 3-5 short numbered steps.",
        "example": "Give 2 concrete, step-by-step worked examples or real-world applications of this topic so a student can actually see how it works in practice.",
        "diagram": (
            "Draw a super clear, well-aligned ASCII/Unicode box-and-arrow conceptual diagram illustrating how this topic works (flow, hierarchy, or process). "
            "Wrap the diagram in plain text lines with no HTML tags, followed by a concise 3-line walkthrough explaining each arrow/stage."
        ),
        "exam_answer": (
            "Write a clean, well-structured university exam-oriented answer for this topic with clear sections: "
            "1. Introduction / Definition, 2. Core Mechanism / Principles (with formula if applicable), 3. Worked Example, "
            "4. Advantages & Limitations (where relevant), 5. Concise Conclusion."
        ),
    }

    titles = {
        "simpler": "Simplified Explanation",
        "example": "Worked Examples & Applications",
        "diagram": "Concept Diagram",
        "exam_answer": "Exam-Oriented Structured Answer",
    }

    raw, err = _call_gemini(f"{base_ctx}\n\n{text_prompts[act]}", timeout_ms=40000)
    if err or not raw:
        return None, err or "Gemini API did not return a response."

    return {
        "action": act,
        "topic_title": topic_title,
        "ai_model": _get_gemini_model(),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data": {
            "title": titles[act],
            "content": raw.strip(),
        },
    }, None


def _format_important_points_text(ip: Dict[str, Any]) -> str:
    if not isinstance(ip, dict):
        return ""
    lines = []
    if ip.get("key_concepts"):
        lines.append("Key Concepts: " + " ".join(f"{c.get('title')}: {c.get('explanation')}." for c in ip["key_concepts"]))
    if ip.get("important_definitions"):
        lines.append("Important Definitions: " + " ".join(f"{d.get('term')}: {d.get('definition')}." for d in ip["important_definitions"]))
    if ip.get("important_formulas"):
        lines.append("Important Formulas: " + " ".join(f"{f.get('name')}: {f.get('formula')}. {f.get('explanation')}" for f in ip["important_formulas"]))
    if ip.get("exam_oriented_points"):
        lines.append("Exam-Oriented Points: " + " ".join(ip["exam_oriented_points"]))
    if ip.get("must_remember_topics"):
        lines.append("Must-Remember Topics: " + " ".join(ip["must_remember_topics"]))
    if ip.get("important_differences"):
        lines.append("Important Differences: " + " ".join(
            f"{df.get('topic_a')} versus {df.get('topic_b')}: {df.get('difference')}" if df.get("topic_a") or df.get("topic_b") else df.get("difference", "")
            for df in ip["important_differences"]
        ))
    if ip.get("common_mistakes"):
        lines.append("Common Mistakes to Avoid: " + " ".join(ip["common_mistakes"]))
    if ip.get("practical_applications"):
        lines.append("Practical Applications: " + " ".join(ip["practical_applications"]))
    return "\n".join(lines).strip()


def build_audio_script_source(content_mode: str, payload: Dict[str, Any]) -> Tuple[str, str]:
    """Build clean readable text and audio title from Topic Intelligence payload."""
    mode = (content_mode or "full_explanation").strip().lower()
    topic_title = (payload.get("title") or "Topic Revision").strip()

    if mode == "important_points":
        ip_txt = _format_important_points_text(payload.get("important_points") or {})
        text = f"Important Points for {topic_title}.\n{ip_txt or payload.get('short_gist') or ''}".strip()
        return f"{topic_title} — Important Points", text

    if mode == "gist":
        text = f"Short Gist of {topic_title}. {payload.get('short_gist') or payload.get('explanation') or ''}".strip()
        return f"{topic_title} — Short Gist", text

    if mode == "definitions":
        defs = payload.get("definitions") or []
        if not defs:
            text = f"Key Concepts of {topic_title}. " + ". ".join(
                f"{c.get('name')}: {c.get('description') or c.get('reason') or ''}"
                for c in (payload.get("important_concepts") or [])
            )
        else:
            text = f"Important Definitions for {topic_title}. " + " ".join(
                f"{d.get('term')}: {d.get('definition')}" for d in defs
            )
        return f"{topic_title} — Definitions", text.strip()

    if mode == "quick_revision":
        bullets = payload.get("quick_revision_notes") or payload.get("key_points") or []
        text = f"Quick Revision Summary for {topic_title}. {payload.get('short_gist') or ''} " + " ".join(bullets)
        return f"{topic_title} — Quick Revision", text.strip()

    # full_explanation
    parts = [f"Topic Intelligence Guide: {topic_title}."]
    if payload.get("short_gist"):
        parts.append(f"Gist: {payload['short_gist']}")
    if payload.get("explanation"):
        parts.append(payload["explanation"])
    ip_txt = _format_important_points_text(payload.get("important_points") or {})
    if ip_txt:
        parts.append("Important Points:\n" + ip_txt)
    if payload.get("key_points"):
        parts.append("Key points to remember: " + " ".join(payload["key_points"]))
    if payload.get("quick_revision_notes"):
        parts.append("Quick revision summary: " + " ".join(payload["quick_revision_notes"]))
    return f"{topic_title} — Full Explanation", "\n\n".join(parts).strip()
