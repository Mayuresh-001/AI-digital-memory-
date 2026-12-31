import base64
import io
import os
import sys
import time
import zipfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from fastapi import HTTPException
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from backend.database import init_db, seed_demo_data, get_db
from backend.routes.auth_routes import register, RegisterRequest
from backend.routes.memory_engine_routes import (
    AssistantQueryRequest,
    DocumentUploadRequest,
    MemoryCreateRequest,
    MemoryUpdateRequest,
    SemanticSearchRequest,
    create_memory,
    delete_document,
    delete_memory,
    get_document_detail,
    get_memory_detail,
    get_memory_overview,
    list_documents,
    list_memories,
    memory_assistant,
    semantic_search,
    update_memory,
    upload_and_process_document,
)


def make_test_pdf_bytes() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    lines = [
        "Probability Theory and Bayes Theorem Lecture Notes",
        "Probability measures the likelihood of an event occurring in a sample space.",
        "Bayes Theorem is defined as updating prior probability using observed evidence.",
        "Conditional Probability refers to the probability of event A given event B occurred.",
        "Key Formulas:",
        "P(A | B) = (P(B | A) * P(A)) / P(B)",
        "E[X] = sum(x_i * P(x_i))",
        "Var(X) = E[X^2] - (E[X])^2",
        "Linear Regression models the relationship between predictor X and target y.",
        "Ordinary Least Squares formula: beta = (X^T X)^(-1) X^T y",
    ]
    y = 740
    c.setFont("Helvetica", 12)
    for ln in lines:
        c.drawString(50, y, ln)
        y -= 24
    c.showPage()
    c.save()
    return buf.getvalue()


def make_test_docx_bytes() -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        '<w:p><w:r><w:t>Operating Systems Scheduling Notes</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>Deadlock is defined as a state where processes wait indefinitely for resources held by each other.</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>Round Robin uses a fixed time quantum q for fair CPU scheduling.</w:t></w:r></w:p>'
        '</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def make_test_pptx_bytes() -> bytes:
    s1 = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody>'
        '<a:p><a:r><a:t>DBMS Normalization and ACID Properties</a:t></a:r></a:p>'
        '<a:p><a:r><a:t>Normalization refers to organizing tables to minimize data redundancy.</a:t></a:r></a:p>'
        '</p:txBody></p:sp></p:spTree></p:cSld></p:sld>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ppt/slides/slide1.xml", s1)
    return buf.getvalue()


def run():
    print("=" * 72)
    print("  AI DIGITAL MEMORY ENGINE — 9-STEP END-TO-END VERIFICATION")
    print("=" * 72)

    init_db()
    seed_demo_data()

    ts = int(time.time())
    u1_email = f"me_alice_{ts}@test.edu"
    u2_email = f"me_bob_{ts}@test.edu"
    u1 = register(RegisterRequest(name="Alice Test", email=u1_email, password="password123", subjects_interest="Machine Learning, Mathematics"))["student"]
    u2 = register(RegisterRequest(name="Bob Test", email=u2_email, password="password123", subjects_interest="Biology"))["student"]

    created_doc_ids = []
    try:
        # STEP 1: Create, Edit, Filter a smart memory
        last_month = (datetime.now() - timedelta(days=20)).strftime("%Y-%m-%d")
        m_res = create_memory(
            MemoryCreateRequest(
                title="Linear Regression & Gradient Descent",
                content="Linear Regression predicts continuous values by minimizing mean squared error. Gradient descent updates theta = theta - alpha * grad(J). Bias-variance tradeoff balances underfitting and overfitting.",
                memory_type="Concepts",
                semester="Sem 4",
                tags=["ML", "regression", "midterm"],
                study_date=last_month,
            ),
            current_student=u1,
        )
        assert m_res["status"] == "success"
        mem_id = m_res["memory"]["id"]
        upd_res = update_memory(mem_id, MemoryUpdateRequest(tags=["ML", "OLS", "regression"]), current_student=u1)
        assert "OLS" in upd_res["memory"]["tags"]
        lst = list_memories(tag="OLS", semester="Sem 4", current_student=u1)
        assert any(m["id"] == mem_id for m in lst["memories"])
        print("  [OK] 1. Smart Memory created, updated, tagged, and filtered cleanly")

        # STEP 2-5: Upload real PDF, extract text, summarize, save extracted knowledge
        pdf_bytes = make_test_pdf_bytes()
        pdf_b64 = "data:application/pdf;base64," + base64.b64encode(pdf_bytes).decode()
        up_res = upload_and_process_document(
            DocumentUploadRequest(
                name="Probability_Bayes_Notes.pdf",
                data=pdf_b64,
                mime_type="application/pdf",
                size=len(pdf_bytes),
                semester="Sem 4",
                tags=["probability", "exam"],
            ),
            current_student=u1,
        )
        assert up_res["status"] == "success", f"PDF upload failed: {up_res}"
        doc = up_res["document"]
        created_doc_ids.append(doc["id"])
        assert doc["processing_status"] == "completed"
        assert "Bayes" in doc["summary"] or "Probability" in doc["summary"]
        assert len(doc["key_concepts"]) >= 3
        assert len(doc["formulas"]) >= 2
        assert doc["chunk_count"] >= 1
        assert doc["memory_count"] >= 2
        print(f"  [OK] 2-5. PDF uploaded & processed ({doc['extractor_used']}): {doc['chunk_count']} chunks, {len(doc['concepts'] if 'concepts' in doc else doc['key_concepts'])} concepts, {len(doc['formulas'])} formulas, {doc['memory_count']} memories")

        # Also verify DOCX & PPTX extraction work cleanly
        docx_b64 = base64.b64encode(make_test_docx_bytes()).decode()
        docx_res = upload_and_process_document(DocumentUploadRequest(name="OS_Scheduling.docx", data=docx_b64, semester="Sem 4"), current_student=u1)
        assert docx_res["status"] == "success" and docx_res["document"]["processing_status"] == "completed"
        created_doc_ids.append(docx_res["document"]["id"])

        pptx_b64 = base64.b64encode(make_test_pptx_bytes()).decode()
        pptx_res = upload_and_process_document(DocumentUploadRequest(name="DBMS_Slides.pptx", data=pptx_b64, semester="Sem 4"), current_student=u1)
        assert pptx_res["status"] == "success" and pptx_res["document"]["processing_status"] == "completed"
        created_doc_ids.append(pptx_res["document"]["id"])
        print("  [OK] Extra: DOCX & PPTX documents extracted and indexed successfully")

        # Verify unsupported file type rejected
        try:
            upload_and_process_document(DocumentUploadRequest(name="malware.exe", data=base64.b64encode(b"bad").decode()), current_student=u1)
            raise AssertionError("Expected .exe upload to be rejected")
        except HTTPException as exc:
            assert exc.status_code == 400
        print("  [OK] Security: Unsupported file extension rejected with HTTP 400")

        # STEP 6: Natural-language semantic search (vector + temporal + synonym)
        s1 = semantic_search(SemanticSearchRequest(query="What did I study about linear regression last month?"), current_student=u1)
        assert s1["status"] == "success" and len(s1["results"]) >= 1
        assert s1["temporal_filter"] == "last month"
        assert any("Linear Regression" in r["title"] for r in s1["results"])

        s2 = semantic_search(SemanticSearchRequest(query="OLS beta matrix"), current_student=u1)
        assert len(s2["results"]) >= 1
        print(f"  [OK] 6. Semantic search works (temporal='{s1['temporal_filter']}', top match={s1['results'][0]['similarity_pct']}%)")

        # STEP 7-8: AI Memory Assistant Q&A + exact source citation + comparison + anti-hallucination
        ans_pdf = memory_assistant(AssistantQueryRequest(question="What formulas did I save for probability?", compare_document_id=doc["id"]), current_student=u1)
        assert ans_pdf["found"] is True
        assert any(c.get("document_id") == doc["id"] or "Probability_Bayes_Notes.pdf" in c.get("title", "") for c in ans_pdf["citations"])
        assert "P(A | B)" in ans_pdf["answer"] or "Var(X)" in ans_pdf["answer"]

        ans_cmp = memory_assistant(AssistantQueryRequest(question="Compare my previous notes with this new document.", compare_document_id=doc["id"]), current_student=u1)
        assert ans_cmp["found"] is True and ans_cmp["intent"] == "compare"
        assert "Semantic Overlap" in ans_cmp["answer"]

        ans_miss = memory_assistant(AssistantQueryRequest(question="Explain medieval Byzantine ceramic pottery glazing techniques"), current_student=u1)
        assert ans_miss["found"] is False
        assert "could not find" in ans_miss["answer"].lower()
        print("  [OK] 7-8. AI Assistant answered with exact PDF source citations, compared notes vs doc, and refused to hallucinate")

        # STEP 9: Persistence & strict user-level isolation
        ov = get_memory_overview(current_student=u1)
        assert ov["stats"]["total_memories"] >= 4
        assert ov["stats"]["total_documents"] == 3
        assert ov["stats"]["total_embeddings"] >= 6

        # Re-query as Bob (u2) -> must see ZERO of Alice's memories/documents
        bob_mems = list_memories(current_student=u2)["memories"]
        bob_docs = list_documents(current_student=u2)["documents"]
        assert len(bob_mems) == 0 and len(bob_docs) == 0
        try:
            get_memory_detail(mem_id, current_student=u2)
            raise AssertionError("Bob should NOT access Alice's memory")
        except HTTPException as exc:
            assert exc.status_code == 404
        try:
            get_document_detail(doc["id"], current_student=u2)
            raise AssertionError("Bob should NOT access Alice's document")
        except HTTPException as exc:
            assert exc.status_code == 404
        print("  [OK] 9. Persistence & strict multi-user isolation verified (zero cross-user leakage)")

        print("\n" + "=" * 72)
        print("  ALL AI DIGITAL MEMORY ENGINE TESTS PASSED! SUCCESS")
        print("=" * 72)
    finally:
        # Clean up uploaded test files & synthetic test users cleanly
        for did in created_doc_ids:
            try:
                delete_document(did, current_student=u1)
            except Exception:
                pass
        conn = get_db()
        conn.cursor().execute("DELETE FROM students WHERE id IN (?, ?)", (u1["id"], u2["id"]))
        conn.commit()
        conn.close()


if __name__ == "__main__":
    run()
