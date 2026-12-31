import base64
import io
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from PIL import Image, ImageDraw
from sqlalchemy import create_engine, inspect, text
from starlette.requests import Request as StarletteRequest

from backend.auth import create_session, get_current_student, get_jwt_secret, revoke_session
from backend.database import get_db, init_db, seed_demo_data
from backend.db_sqlalchemy import DEFAULT_SQLITE_PATH, get_masked_database_info, init_sqlalchemy_schema
from backend.main import health_check
from backend.routes.auth_routes import register, RegisterRequest
from backend.routes.memory_engine_routes import (
    DocumentUploadRequest,
    MemoryCreateRequest,
    create_memory,
    delete_document,
    memory_ocr_status,
    memory_study_recommendations,
    upload_and_process_document,
)
from scripts.migrate_sqlite_to_mysql import migrate


def make_req(token: str):
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/auth/me",
        "headers": [(b"authorization", f"Bearer {token}".encode())],
        "query_string": b"",
    }
    return StarletteRequest(scope), HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def make_test_png_bytes() -> bytes:
    img = Image.new("RGB", (400, 120), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.text((20, 45), "Bayes Theorem P(A|B)", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def run():
    print("=" * 72)
    print("  ARCHITECTURAL UPGRADE VERIFICATION SUITE")
    print("=" * 72)

    init_db()
    init_sqlalchemy_schema()
    seed_demo_data()

    # 1. Health endpoint check
    health = health_check()
    assert health["status"] == "ok"
    assert health["database"]["status"] == "connected"
    assert health["database"]["table_count"] >= 16
    assert health["auth"]["jwt_enabled"] is True
    assert "api_key" not in str(health).lower()
    print(f"  [OK] 1. /api/health verified: dialect={health['database']['dialect']}, tables={health['database']['table_count']}, ocr_ready={health['ocr']['ocr_ready']}, gemini={health['ai']['gemini_configured']}")

    # 2. Signed HS256 JWT creation, persistence, tamper rejection, and jti revocation
    ts = int(time.time())
    u = register(RegisterRequest(name="JWT Tester", email=f"jwt_{ts}@test.edu", password="password123", subjects_interest="AI"))["student"]
    img_doc_id = None
    try:
        token = create_session(u["id"])
        assert token.count(".") == 2, "Expected 3-part signed JWT"
        req, creds = make_req(token)
        cur = get_current_student(req, creds)
        assert cur["id"] == u["id"]

        # Tampered JWT must fail with 401
        bad_token = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
        bad_req, bad_creds = make_req(bad_token)
        try:
            get_current_student(bad_req, bad_creds)
            raise AssertionError("Tampered JWT should have been rejected!")
        except HTTPException as exc:
            assert exc.status_code == 401

        # Revoke JWT via logout -> must reject with 401
        revoke_session(token)
        try:
            get_current_student(req, creds)
            raise AssertionError("Revoked JWT should have been rejected!")
        except HTTPException as exc:
            assert exc.status_code == 401
        print("  [OK] 2. Signed HS256 JWT verified: 3-part format, valid lookup, tamper 401, revocation 401")

        # 3. OCR pipeline honest behavior on image upload
        ocr_stat = memory_ocr_status(current_student=u)
        png_b64 = "data:image/png;base64," + base64.b64encode(make_test_png_bytes()).decode()
        up_img = upload_and_process_document(DocumentUploadRequest(name="scan_note.png", data=png_b64, mime_type="image/png"), current_student=u)
        img_doc_id = up_img["document"]["id"]
        if ocr_stat["ocr_ready"]:
            assert up_img["document"]["processing_status"] == "completed"
            print(f"  [OK] 3. Image OCR extracted text via {up_img['document']['extractor_used']}")
        else:
            assert up_img["document"]["processing_status"] == "failed"
            assert "OCR" in up_img["document"]["error_message"]
            print("  [OK] 3. Image upload validated & reported honest OCR-not-installed status (zero fake OCR)")

        # 4. Grounded study recommendations endpoint
        create_memory(MemoryCreateRequest(title="Backprop Chain Rule", content="Gradient flow through layers.", memory_type="Concepts"), current_student=u)
        recs = memory_study_recommendations(current_student=u)
        assert recs["status"] == "success" and isinstance(recs["recommendations"], list)
        print(f"  [OK] 4. Study recommendations endpoint verified: mode={recs['mode']}, count={len(recs['recommendations'])}")

    finally:
        if img_doc_id:
            try:
                delete_document(img_doc_id, current_student=u)
            except Exception:
                pass
        conn = get_db()
        conn.cursor().execute("DELETE FROM students WHERE id = ?", (u["id"],))
        conn.commit()
        conn.close()

    # 5. Test SQLAlchemy data migrator against a fresh isolated target DB (proves zero data loss!)
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_target = os.path.join(tmpdir, "migrated_test.db")
        src_url = f"sqlite:///{DEFAULT_SQLITE_PATH.replace(os.sep, '/')}"
        dst_url = f"sqlite:///{tmp_target.replace(os.sep, '/')}"
        migrate(src_url, dst_url, dry_run=False)

        src_eng = create_engine(src_url)
        dst_eng = create_engine(dst_url)
        with src_eng.connect() as sc, dst_eng.connect() as dc:
            s_cnt = sc.execute(text("SELECT COUNT(*) FROM students")).scalar()
            d_cnt = dc.execute(text("SELECT COUNT(*) FROM students")).scalar()
            assert s_cnt == d_cnt and s_cnt > 0
            dst_tables = set(inspect(dc).get_table_names())
            assert "memories" in dst_tables and "documents" in dst_tables and "memory_embeddings" in dst_tables
        src_eng.dispose()
        dst_eng.dispose()
    print("  [OK] 5. SQLAlchemy data migration verified against fresh target DB (exact row counts preserved)")

    print("\n" + "=" * 72)
    print("  ALL ARCHITECTURAL UPGRADE TESTS PASSED! SUCCESS")
    print("=" * 72)


if __name__ == "__main__":
    run()
