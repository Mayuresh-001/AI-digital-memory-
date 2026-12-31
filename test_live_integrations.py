"""
Real-World Integration Verification Script (Phases 1–4)
=======================================================
Honest verification runner: tests everything runnable right now and explicitly
marks external services (MySQL, Tesseract OCR, Gemini API) as NOT TESTED when
their servers/binaries/API keys are absent — never mocks external success.
"""

import base64
import io
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from fastapi import HTTPException
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from backend.auth import create_session, get_current_student
from backend.database import _translate_sqlite_to_mysql, get_db, init_db, is_mysql_configured, seed_demo_data
from backend.db_sqlalchemy import get_masked_database_info, init_sqlalchemy_schema
from backend.main import health_check
from backend.memory_engine import _classify_gemini_error, get_ocr_capabilities
from backend.routes.auth_routes import register, RegisterRequest
from backend.routes.memory_engine_routes import (
    AssistantQueryRequest,
    DocumentUploadRequest,
    MemoryCreateRequest,
    create_memory,
    delete_document,
    generate_document_questions,
    get_document_detail,
    get_memory_detail,
    list_documents,
    list_memories,
    memory_assistant,
    upload_and_process_document,
)
from backend.routes.subject_routes import create_subject, create_topic, SubjectCreate, TopicCreate


def make_multipage_pdf() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica", 12)
    c.drawString(50, 740, "Page 1: Operating Systems Scheduling Notes")
    c.drawString(50, 710, "Deadlock is defined as a state where processes wait indefinitely for resources.")
    c.drawString(50, 680, "Turnaround Time = Completion Time - Arrival Time")
    c.showPage()
    c.setFont("Helvetica", 12)
    c.drawString(50, 740, "Page 2: Memory Management and Paging")
    c.drawString(50, 710, "Virtual Memory refers to abstracting physical RAM so programs see contiguous memory.")
    c.drawString(50, 680, "Effective Access Time = p * page_fault_time + (1 - p) * memory_time")
    c.showPage()
    c.save()
    return buf.getvalue()


def make_scanned_pdf() -> bytes:
    img = Image.new("RGB", (600, 200), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.text((30, 80), "Scanned Lecture Page: Bayes Theorem P(A|B)", fill=(0, 0, 0))
    img_buf = io.BytesIO()
    img.save(img_buf, format="JPEG")
    img_buf.seek(0)

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.drawImage(ImageReader(img_buf), 40, 500, width=500, height=166)
    c.showPage()
    c.save()
    return buf.getvalue()


def run():
    results = {}
    print("=" * 74)
    print("  REAL-WORLD INTEGRATION VERIFICATION (PHASES 1–4)")
    print("=" * 74)

    init_db()
    init_sqlalchemy_schema()
    seed_demo_data()

    # Check external service availability honestly
    mysql_live = is_mysql_configured()
    ocr_caps = get_ocr_capabilities()
    gemini_live = bool(os.environ.get("GEMINI_API_KEY", "").strip())

    # Validate SQLite -> MySQL SQL translator unit logic
    assert _translate_sqlite_to_mysql("INSERT OR IGNORE INTO t (a) VALUES (?)") == "INSERT IGNORE INTO t (a) VALUES (%s)"
    assert _translate_sqlite_to_mysql("INSERT OR REPLACE INTO t (a) VALUES (?)") == "REPLACE INTO t (a) VALUES (%s)"
    assert "SEPARATOR ','" in _translate_sqlite_to_mysql("SELECT GROUP_CONCAT(tag, ',') FROM memory_tags")
    assert _translate_sqlite_to_mysql("PRAGMA foreign_keys = ON;") == "SET FOREIGN_KEY_CHECKS = 1"

    # Validate Gemini error classification never exposes secrets
    assert "rate limit" in _classify_gemini_error(Exception("429 RESOURCE_EXHAUSTED key=SECRET")).lower()
    assert "SECRET" not in _classify_gemini_error(Exception("429 RESOURCE_EXHAUSTED key=SECRET"))
    assert "timed out" in _classify_gemini_error(Exception("DEADLINE_EXCEEDED timeout")).lower()

    ts = int(time.time())
    u1 = register(RegisterRequest(name="Alice Integration", email=f"live_a_{ts}@test.edu", password="password123", subjects_interest="OS"))["student"]
    u2 = register(RegisterRequest(name="Bob Integration", email=f"live_b_{ts}@test.edu", password="password123", subjects_interest="Biology"))["student"]
    created_docs = []

    try:
        # TEST 1: Register & DB info
        health = health_check()
        results["MySQL live server connection"] = "TESTED SUCCESSFULLY" if (mysql_live and health["database"]["status"] == "connected") else "NOT TESTED (MySQL server / DATABASE_URL not configured)"
        results["TEST 1: Student registration (active DB)"] = f"TESTED SUCCESSFULLY (dialect={health['database']['dialect']})"

        # TEST 2: Subject, topic, academic memory
        sub = create_subject(SubjectCreate(name="Operating Systems", code="CS301", color="#2563eb"), current_student=u1)
        top = create_topic(TopicCreate(subject_id=sub["id"], title="CPU Scheduling", difficulty="Medium", notes="Round Robin uses time quantum q."), current_student=u1)
        mem = create_memory(MemoryCreateRequest(title="OS Scheduling Note", content="Round Robin prevents starvation.", memory_type="Notes", subject_id=sub["id"], topic_id=top["id"]), current_student=u1)
        assert mem["status"] == "success"
        results["TEST 2: Create subject, topic & memory"] = "TESTED SUCCESSFULLY"

        # TEST 3 & 4: Upload multi-page selectable PDF via real pypdf, preserving [Page 1] & [Page 2]
        pdf_bytes = make_multipage_pdf()
        pdf_b64 = "data:application/pdf;base64," + base64.b64encode(pdf_bytes).decode()
        up = upload_and_process_document(DocumentUploadRequest(name="OS_TwoPage.pdf", data=pdf_b64, mime_type="application/pdf", subject_id=sub["id"]), current_student=u1)
        assert up["status"] == "success"
        doc = up["document"]
        created_docs.append(doc["id"])
        assert doc["extractor_used"].startswith("pypdf"), f"Expected pypdf, got {doc['extractor_used']}"
        detail = get_document_detail(doc["id"], current_student=u1)["document"]
        assert "[Page 1]" in detail["extracted_text"] and "[Page 2]" in detail["extracted_text"]
        results["TEST 3–4: Multi-page PDF upload & pypdf extraction"] = f"TESTED SUCCESSFULLY ({doc['extractor_used']}, 2 pages preserved)"

        # Duplicate upload prevention (SHA-256)
        dup = upload_and_process_document(DocumentUploadRequest(name="OS_TwoPage_copy.pdf", data=pdf_b64, mime_type="application/pdf", subject_id=sub["id"]), current_student=u1)
        assert dup["status"] == "duplicate" and dup["duplicate"] is True
        results["Duplicate document prevention (SHA-256)"] = "TESTED SUCCESSFULLY"

        # Scanned PDF detection & OCR
        scanned_b64 = "data:application/pdf;base64," + base64.b64encode(make_scanned_pdf()).decode()
        sc_up = upload_and_process_document(DocumentUploadRequest(name="scanned_lecture.pdf", data=scanned_b64, mime_type="application/pdf"), current_student=u1)
        created_docs.append(sc_up["document"]["id"])
        if ocr_caps["ocr_ready"]:
            assert sc_up["document"]["processing_status"] == "completed"
            results["Scanned PDF OCR"] = f"TESTED SUCCESSFULLY ({sc_up['document']['extractor_used']})"
        else:
            assert sc_up["document"]["processing_status"] == "failed"
            assert "scanned" in sc_up["document"]["error_message"].lower() or "ocr" in sc_up["document"]["error_message"].lower()
            results["Scanned PDF OCR"] = "NOT TESTED (neither Tesseract OCR nor GEMINI_API_KEY configured; honest failure reported)"

        # TEST 5 & Questions generation
        q_res = generate_document_questions(doc["id"], current_student=u1)
        assert q_res["status"] == "success" and len(q_res["questions"]) >= 1
        if gemini_live:
            results["TEST 5: Live Gemini summarization & question gen"] = f"TESTED SUCCESSFULLY (mode={q_res['mode']})"
        else:
            results["TEST 5: Live Gemini summarization & question gen"] = "NOT TESTED (GEMINI_API_KEY not set; local grounded extractive fallback verified)"

        # TEST 6 & 7: Assistant grounded Q&A referencing uploaded PDF
        ans = memory_assistant(AssistantQueryRequest(question="What is deadlock and Turnaround Time?", compare_document_id=doc["id"]), current_student=u1)
        assert ans["found"] is True and any("OS_TwoPage.pdf" in c.get("title", "") for c in ans["citations"])
        results["TEST 6–7: Saved memory + cited assistant Q&A"] = f"TESTED SUCCESSFULLY (mode={ans['mode']})"

        # TEST 8 & 9: Persistence check (fresh DB connection + signed JWT verification)
        tok = create_session(u1["id"])
        from starlette.requests import Request as StarletteRequest
        from fastapi.security import HTTPAuthorizationCredentials
        req = StarletteRequest({"type": "http", "method": "GET", "path": "/api/auth/me", "headers": [(b"authorization", f"Bearer {tok}".encode())], "query_string": b""})
        creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=tok)
        verified_u1 = get_current_student(req, creds)
        assert verified_u1["id"] == u1["id"]
        assert len(list_documents(current_student=verified_u1)["documents"]) >= 1
        results["TEST 8–9: Persistence & JWT session reload"] = "TESTED SUCCESSFULLY"

        # TEST 10: Cross-user isolation
        assert len(list_memories(current_student=u2)["memories"]) == 0
        try:
            get_document_detail(doc["id"], current_student=u2)
            raise AssertionError("Cross-user document leakage!")
        except HTTPException as exc:
            assert exc.status_code == 404
        try:
            get_memory_detail(mem["memory"]["id"], current_student=u2)
            raise AssertionError("Cross-user memory leakage!")
        except HTTPException as exc:
            assert exc.status_code == 404
        results["TEST 10: Multi-user isolation"] = "TESTED SUCCESSFULLY"
    finally:
        for did in created_docs:
            try:
                delete_document(did, current_student=u1)
            except Exception:
                pass
        conn = get_db()
        conn.cursor().execute("DELETE FROM students WHERE id IN (?, ?)", (u1["id"], u2["id"]))
        conn.commit()
        conn.close()

    print("\nSUMMARY STATUS:")
    for k, v in results.items():
        print(f"  - {k}: {v}")
    print("=" * 74)


if __name__ == "__main__":
    run()
