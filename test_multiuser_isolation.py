"""
Multi-User Data Isolation Verification Suite (Two Distinct Google Accounts)
===========================================================================
Tests strict backend & database isolation across every module:
1. Google OAuth account creation (zero fake/demo data for default Google accounts)
2. JWT subject (sub) <-> DB session student_id binding & mismatch rejection
3. Account linking conflict protection (different google_sub -> HTTP 409)
4. Subjects & Topics (read, create, attachments, delete cross-user 404)
5. Study Sessions (read, create on foreign topic 404, update 404, delete 404)
6. Quizzes (topics, questions, custom question, attempt, history isolation)
7. Revision Planner & Topic PDF uploads (cross-user 404, independent plans)
8. Dashboard Analytics (zero shared KPIs, zero demo data leakage)
9. AI Digital Memory Engine (memories, tags, documents, semantic search, AI assistant)
"""

import base64
import os
import sys
import time
from unittest.mock import patch

import jwt
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import Request as StarletteRequest

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from backend.auth import JWT_ALGORITHM, get_current_student, get_jwt_secret
from backend.database import get_db
from backend.routes.analytics_routes import get_dashboard_analytics
from backend.routes.auth_routes import GoogleAuthRequest, google_auth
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
from backend.routes.planner_routes import (
    MarkRevisedRequest,
    TopicPdfUpload,
    get_recommendations,
    mark_topic_revised,
    upload_planner_topic_pdf,
)
from backend.routes.quiz_routes import (
    CustomQuestionCreate,
    QuizSubmission,
    add_custom_question,
    get_quiz_history,
    get_quiz_topics,
    get_topic_questions,
    submit_quiz_attempt,
)
from backend.routes.session_routes import (
    SessionCreate,
    SessionUpdate,
    create_session as add_study_session,
    delete_session,
    list_sessions,
    update_session,
)
from backend.routes.subject_routes import (
    SubjectAttachmentsUpdate,
    SubjectCreate,
    TopicAttachmentsUpdate,
    TopicCreate,
    create_subject,
    create_topic,
    delete_subject,
    delete_topic,
    list_subjects,
    list_topics,
    update_subject_attachments,
    update_topic_attachments,
)


def _assert_http_status(fn, expected_statuses):
    if isinstance(expected_statuses, int):
        expected_statuses = (expected_statuses,)
    try:
        fn()
    except HTTPException as exc:
        assert exc.status_code in expected_statuses, f"Expected HTTP {expected_statuses}, got {exc.status_code}: {exc.detail}"
        return
    raise AssertionError(f"Expected HTTPException {expected_statuses}, but call succeeded")


def _make_req(token: str):
    req = StarletteRequest({
        "type": "http",
        "method": "GET",
        "path": "/api/auth/me",
        "headers": [(b"authorization", f"Bearer {token}".encode())],
        "query_string": b"",
    })
    return req, HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def run():
    print("=" * 74)
    print("  MULTI-USER ISOLATION VERIFICATION (TWO GOOGLE ACCOUNTS)")
    print("=" * 74)

    ts = int(time.time())
    profile_a = {
        "sub": f"iso-google-sub-a-{ts}",
        "email": f"iso_google_a_{ts}@gmail.com",
        "name": "Aarav Google",
        "picture": "https://lh3.googleusercontent.com/a/aarav",
    }
    profile_b = {
        "sub": f"iso-google-sub-b-{ts}",
        "email": f"iso_google_b_{ts}@gmail.com",
        "name": "Diya Google",
        "picture": "https://lh3.googleusercontent.com/a/diya",
    }

    user_a = None
    user_b = None
    doc_a_id = None

    try:
        # 1. Create two distinct Google accounts (no subjects_interest supplied)
        with patch("backend.routes.auth_routes.get_google_client_id", return_value="test-client.apps.googleusercontent.com"):
            with patch("backend.routes.auth_routes.verify_google_id_token", return_value=profile_a):
                res_a = google_auth(GoogleAuthRequest(credential="mock.a", mode="login"))
            with patch("backend.routes.auth_routes.verify_google_id_token", return_value=profile_b):
                res_b = google_auth(GoogleAuthRequest(credential="mock.b", mode="login"))

            # Verify conflicting google_sub on existing email returns 409
            conflict_profile = {**profile_a, "sub": f"different-sub-{ts}"}
            with patch("backend.routes.auth_routes.verify_google_id_token", return_value=conflict_profile):
                _assert_http_status(
                    lambda: google_auth(GoogleAuthRequest(credential="mock.conflict", mode="login")),
                    409,
                )

        assert res_a["is_new_account"] is True and res_b["is_new_account"] is True
        user_a, tok_a = res_a["student"], res_a["token"]
        user_b, tok_b = res_b["student"], res_b["token"]
        assert user_a["id"] != user_b["id"]
        assert user_a["email"] != user_b["email"]
        assert res_a["workspace"]["id"] != res_b["workspace"]["id"]
        assert res_a["workspace"]["workspace_uid"] != res_b["workspace"]["workspace_uid"]
        assert res_a["workspace"]["is_demo"] is False and res_b["workspace"]["is_demo"] is False
        assert res_a["workspace"]["owner_student_id"] == user_a["id"]
        assert res_b["workspace"]["owner_student_id"] == user_b["id"]
        print(
            f"  [OK] 1. Two distinct Google accounts & unique workspaces created "
            f"(A: uid={user_a['id']}/wid={res_a['workspace']['id']}, B: uid={user_b['id']}/wid={res_b['workspace']['id']}); "
            "sub conflict blocked (409)"
        )

        # 2. Verify JWT sub & wid strictly bind to the correct user & workspace (tampered sub or wid rejected)
        me_a = get_current_student(*_make_req(tok_a))
        me_b = get_current_student(*_make_req(tok_b))
        assert me_a["id"] == user_a["id"] and me_b["id"] == user_b["id"]
        assert me_a["workspace_id"] == res_a["workspace"]["id"]
        assert me_b["workspace_id"] == res_b["workspace"]["id"]
        decoded_a = jwt.decode(tok_a, get_jwt_secret(), algorithms=[JWT_ALGORITHM])
        decoded_a["sub"] = str(user_b["id"])  # forge sub pointing to B while keeping A's jti
        tampered_sub = jwt.encode(decoded_a, get_jwt_secret(), algorithm=JWT_ALGORITHM)
        _assert_http_status(lambda: get_current_student(*_make_req(tampered_sub)), 401)
        decoded_w = jwt.decode(tok_a, get_jwt_secret(), algorithms=[JWT_ALGORITHM])
        decoded_w["wid"] = int(res_b["workspace"]["id"])  # forge wid pointing to B's workspace
        tampered_wid = jwt.encode(decoded_w, get_jwt_secret(), algorithm=JWT_ALGORITHM)
        _assert_http_status(lambda: get_current_student(*_make_req(tampered_wid)), 401)
        print("  [OK] 2. JWT sub & wid strictly bound to DB session/workspace (forged sub/wid -> 401)")

        # 3. Verify brand-new Google accounts receive ZERO demo/shared data
        for label, u in [("A", me_a), ("B", me_b)]:
            dash = get_dashboard_analytics(current_student=u)
            assert dash["kpis"]["total_topics"] == 0, f"User {label} leaked starter/demo topics!"
            assert dash["kpis"]["total_sessions"] == 0, f"User {label} leaked starter/demo sessions!"
            assert dash["kpis"]["total_study_minutes"] == 0
            assert dash["kpis"]["average_quiz_score"] == 0.0
            assert dash["study_today"] is None
            assert dash["recent_activity"] == []
            assert list_subjects(current_student=u)["subjects"] == []
            assert list_topics(current_student=u)["topics"] == []
            assert list_sessions(current_student=u)["sessions"] == []
            assert get_quiz_history(current_student=u)["attempts"] == []
            assert list_memories(current_student=u)["memories"] == []
            assert list_documents(current_student=u)["documents"] == []
        print("  [OK] 3. New Google accounts start 100% clean (zero demo/fake sessions, zero shared subjects)")

        # 4. User A creates private subjects, topics, attachments, sessions, quizzes, revisions, memory & doc
        sub_a = create_subject(SubjectCreate(name="Aerodynamics Private A", code="AERO401", color="#2563eb"), current_student=me_a)["id"]
        top_a = create_topic(TopicCreate(subject_id=sub_a, title="Bernoulli Lift A", difficulty="Hard", notes="Secret A formula: P + 0.5*rho*v^2 = const"), current_student=me_a)["id"]
        sess_a = add_study_session(SessionCreate(topic_id=top_a, study_date="2027-01-01", duration_minutes=60, difficulty="Hard", quiz_score=92.0, notes="A private study log"), current_student=me_a)["id"]
        q_a = add_custom_question(top_a, CustomQuestionCreate(
            question_text="User A private question about Bernoulli?",
            option_a="Lift", option_b="Drag", option_c="Mass", option_d="Torque",
            correct_option="A", explanation="Private A explanation",
        ), current_student=me_a)["id"]
        attempt_a = submit_quiz_attempt(top_a, QuizSubmission(answers={q_a: "A"}), current_student=me_a)
        assert attempt_a["score"] == 100.0
        mark_topic_revised(top_a, MarkRevisedRequest(notes="A revision note"), current_student=me_a)
        mem_a = create_memory(MemoryCreateRequest(
            title="Secret Lift Insight A",
            content="Bernoulli principle relates static pressure and dynamic pressure for User A only.",
            memory_type="Concepts",
            subject_id=sub_a,
            topic_id=top_a,
            tags=["aero-secret-a"],
        ), current_student=me_a)["memory"]
        txt_b64 = base64.b64encode(b"User A private aerodynamics document about Kutta-Joukowski theorem: L = rho * V * Gamma.").decode()
        doc_a = upload_and_process_document(DocumentUploadRequest(
            name="UserA_Aero_Secret.txt",
            data=txt_b64,
            mime_type="text/plain",
            subject_id=sub_a,
            topic_id=top_a,
        ), current_student=me_a)["document"]
        doc_a_id = doc_a["id"]

        # 5. User B creates completely different private data
        sub_b = create_subject(SubjectCreate(name="Botany Private B", code="BOT101", color="#059669"), current_student=me_b)["id"]
        top_b = create_topic(TopicCreate(subject_id=sub_b, title="Photosynthesis B", difficulty="Easy", notes="Secret B note: chloroplasts convert sunlight to ATP"), current_student=me_b)["id"]
        add_study_session(SessionCreate(topic_id=top_b, study_date="2027-01-01", duration_minutes=25, difficulty="Easy", quiz_score=60.0, notes="B private study log"), current_student=me_b)

        # 6. Verify Analytics & Lists are completely independent
        dash_a = get_dashboard_analytics(current_student=me_a)
        dash_b = get_dashboard_analytics(current_student=me_b)
        assert dash_a["kpis"]["total_study_minutes"] == 60
        assert dash_b["kpis"]["total_study_minutes"] == 25
        assert dash_a["study_today"]["title"] == "Bernoulli Lift A"
        assert dash_b["study_today"]["title"] == "Photosynthesis B"
        assert [s["name"] for s in list_subjects(current_student=me_b)["subjects"]] == ["Botany Private B"]
        assert [t["title"] for t in list_topics(current_student=me_b)["topics"]] == ["Photosynthesis B"]
        assert len(list_sessions(current_student=me_b)["sessions"]) == 1
        assert list_sessions(current_student=me_b)["sessions"][0]["notes"] == "B private study log"
        assert [qt["title"] for qt in get_quiz_topics(current_student=me_b)["topics"]] == ["Photosynthesis B"]
        assert get_quiz_history(current_student=me_b)["attempts"] == []
        assert [r["title"] for r in get_recommendations(current_student=me_b)["recommendations"]] == ["Photosynthesis B"]
        assert list_memories(current_student=me_b)["memories"] == []
        assert list_documents(current_student=me_b)["documents"] == []
        assert get_memory_overview(current_student=me_b)["stats"]["total_memories"] == 0
        print("  [OK] 4. Analytics, subjects, topics, sessions, quizzes, planner, memories & docs are 100% independent")

        # 7. Verify User B CANNOT read, modify, or delete ANY of User A's records
        _assert_http_status(lambda: update_subject_attachments(sub_a, SubjectAttachmentsUpdate(attachments=[]), current_student=me_b), 404)
        _assert_http_status(lambda: delete_subject(sub_a, current_student=me_b), 404)
        _assert_http_status(lambda: create_topic(TopicCreate(subject_id=sub_a, title="Hijack"), current_student=me_b), 404)
        _assert_http_status(lambda: update_topic_attachments(top_a, TopicAttachmentsUpdate(attachments=[]), current_student=me_b), 404)
        _assert_http_status(lambda: delete_topic(top_a, current_student=me_b), 404)
        _assert_http_status(lambda: add_study_session(SessionCreate(topic_id=top_a, study_date="2027-01-01", duration_minutes=10), current_student=me_b), 404)
        _assert_http_status(lambda: update_session(sess_a, SessionUpdate(notes="Hijacked"), current_student=me_b), 404)
        _assert_http_status(lambda: delete_session(sess_a, current_student=me_b), 404)
        _assert_http_status(lambda: get_topic_questions(top_a, current_student=me_b), 404)
        _assert_http_status(lambda: add_custom_question(top_a, CustomQuestionCreate(question_text="X", option_a="1", option_b="2", option_c="3", option_d="4", correct_option="A"), current_student=me_b), 404)
        _assert_http_status(lambda: submit_quiz_attempt(top_a, QuizSubmission(answers={q_a: "A"}), current_student=me_b), 404)
        _assert_http_status(lambda: mark_topic_revised(top_a, MarkRevisedRequest(notes="Hijack"), current_student=me_b), 404)
        _assert_http_status(lambda: upload_planner_topic_pdf(top_a, TopicPdfUpload(name="hijack.pdf", data="data:application/pdf;base64,AA=="), current_student=me_b), 404)
        _assert_http_status(lambda: get_memory_detail(mem_a["id"], current_student=me_b), 404)
        _assert_http_status(lambda: update_memory(mem_a["id"], MemoryUpdateRequest(title="Hijacked"), current_student=me_b), 404)
        _assert_http_status(lambda: delete_memory(mem_a["id"], current_student=me_b), 404)
        _assert_http_status(lambda: get_document_detail(doc_a_id, current_student=me_b), 404)
        _assert_http_status(lambda: delete_document(doc_a_id, current_student=me_b), 404)
        print("  [OK] 5. Cross-user read/create/update/delete blocked with HTTP 404 across all endpoints")

        # 8. Verify semantic search & AI assistant NEVER leak User A's content to User B
        s_b = semantic_search(SemanticSearchRequest(query="Kutta-Joukowski Bernoulli aerodynamic lift"), current_student=me_b)
        assert not any("Kutta" in r.get("full_content", "") or "Bernoulli" in r.get("full_content", "") or "UserA" in r.get("title", "") for r in s_b["results"])
        ans_b = memory_assistant(AssistantQueryRequest(question="What did I save about Kutta-Joukowski theorem and Bernoulli lift?", compare_document_id=doc_a_id), current_student=me_b)
        assert ans_b["found"] is False, f"AI Assistant leaked User A data to User B: {ans_b}"
        assert "Kutta" not in ans_b["answer"]
        print("  [OK] 6. Semantic search & AI Memory Assistant have zero cross-user leakage")

        # 9. Verify workspace persistence across logout, account switch, re-login, and fresh backend process
        import json as _json, subprocess as _subprocess
        from backend.routes.auth_routes import logout as auth_logout
        auth_logout(*_make_req(tok_a), current_student=me_a)
        _assert_http_status(lambda: get_current_student(*_make_req(tok_a)), 401)
        # Re-login as User A in a fresh Python process simulating server restart
        repo_dir = os.path.abspath(os.path.dirname(__file__))
        restart_code = f"""
import json, sys
from unittest.mock import patch
sys.path.insert(0, r"{repo_dir}")
from backend.routes.auth_routes import GoogleAuthRequest, google_auth
from backend.routes.subject_routes import list_subjects
from backend.routes.memory_engine_routes import list_memories
from backend.routes.quiz_routes import get_quiz_history
prof = {profile_a!r}
with patch("backend.routes.auth_routes.get_google_client_id", return_value="test-client.apps.googleusercontent.com"), \\
     patch("backend.routes.auth_routes.verify_google_id_token", return_value=prof):
    r = google_auth(GoogleAuthRequest(credential="mock.a.restart", mode="login"))
u = r["student"]
subs = [s["name"] for s in list_subjects(current_student=u)["subjects"]]
mems = [m["title"] for m in list_memories(current_student=u)["memories"]]
qcnt = len(get_quiz_history(current_student=u)["attempts"])
print(json.dumps({{"wid": r["workspace"]["id"], "wuid": r["workspace"]["workspace_uid"], "subs": subs, "mems": mems, "qcnt": qcnt}}))
"""
        proc = _subprocess.run([sys.executable, "-c", restart_code], capture_output=True, text=True, check=True)
        reloaded = _json.loads(proc.stdout.strip().splitlines()[-1])
        assert reloaded["wid"] == res_a["workspace"]["id"]
        assert reloaded["wuid"] == res_a["workspace"]["workspace_uid"]
        assert "Aerodynamics Private A" in reloaded["subs"]
        assert "Secret Lift Insight A" in reloaded["mems"]
        assert reloaded["qcnt"] == 1
        print("  [OK] 7. Workspace A persisted intact after logout, re-login, and fresh backend process restart")

        print("\n" + "=" * 74)
        print("  ALL MULTI-USER DATA ISOLATION TESTS PASSED! SUCCESS")
        print("=" * 74)
    finally:
        if user_a and doc_a_id:
            try:
                delete_document(doc_a_id, current_student=user_a)
            except Exception:
                pass
        conn = get_db()
        cur = conn.cursor()
        ids_to_del = [u["id"] for u in (user_a, user_b) if u]
        if ids_to_del:
            placeholders = ", ".join(["?"] * len(ids_to_del))
            cur.execute(f"DELETE FROM students WHERE id IN ({placeholders})", tuple(ids_to_del))
            conn.commit()
        conn.close()


if __name__ == "__main__":
    run()
