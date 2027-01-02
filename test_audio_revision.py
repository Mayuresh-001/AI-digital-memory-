"""
AI Audio Revision & Personal Knowledge Library — Live End-to-End Verification
=============================================================================
Tests real MySQL 8 + Gemini script generation + real neural TTS MP3 synthesis
(English & Hindi) + deduplication + streaming + bookmarks + progress/history +
strict two-workspace isolation.
"""

import os
import sys
import time
from unittest.mock import patch

from fastapi import HTTPException

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from backend.database import get_db
from backend.routes.audio_routes import (
    AudioBookmarkRequest,
    AudioGenerateRequest,
    AudioProgressRequest,
    AudioRegenerateRequest,
    AudioSaveToggleRequest,
    audio_capabilities,
    create_audio_bookmark,
    delete_audio_bookmark,
    delete_audio_revision,
    generate_audio_revision,
    get_audio_detail,
    list_audio_chapters,
    list_audio_library,
    list_audio_sources,
    list_playback_history,
    regenerate_audio_revision,
    stream_audio_file,
    toggle_save_audio,
    update_audio_progress,
)
from backend.routes.auth_routes import GoogleAuthRequest, google_auth


def _assert_404(fn):
    try:
        fn()
    except HTTPException as exc:
        assert exc.status_code == 404, f"Expected 404, got {exc.status_code}: {exc.detail}"
        return
    raise AssertionError("Expected HTTP 404, but call succeeded")


def run():
    print("=" * 74)
    print("  AI AUDIO REVISION & KNOWLEDGE LIBRARY — LIVE VERIFICATION")
    print("=" * 74)

    ts = int(time.time())
    prof_a = {"sub": f"aud-sub-a-{ts}", "email": f"aud_a_{ts}@gmail.com", "name": "Audio User A", "picture": ""}
    prof_b = {"sub": f"aud-sub-b-{ts}", "email": f"aud_b_{ts}@gmail.com", "name": "Audio User B", "picture": ""}

    user_a = None
    user_b = None
    created_ids = []

    try:
        with patch("backend.routes.auth_routes.get_google_client_id", return_value="test-client.apps.googleusercontent.com"):
            with patch("backend.routes.auth_routes.verify_google_id_token", return_value=prof_a):
                user_a = google_auth(GoogleAuthRequest(credential="mock.a", mode="login"))["student"]
            with patch("backend.routes.auth_routes.verify_google_id_token", return_value=prof_b):
                user_b = google_auth(GoogleAuthRequest(credential="mock.b", mode="login"))["student"]

        # 1. Capabilities check
        caps = audio_capabilities(current_student=user_a)
        assert caps["server_tts_ready"] is True, f"Expected server TTS ready, got {caps}"
        lang_codes = {l["code"] for l in caps["languages"]}
        assert "en" in lang_codes and "hi" in lang_codes
        print(f"  [OK] 1. Capabilities verified: edge_tts={caps['edge_tts_available']}, gtts={caps['gtts_available']}, gemini={caps['gemini_script_ready']}, langs={sorted(lang_codes)}")

        # 2. Generate REAL English podcast revision (short)
        en_text = (
            "Bayes Theorem is defined as a way to update prior probability given observed evidence. "
            "Formula: P(A|B) = (P(B|A) * P(A)) / P(B). "
            "It is used widely in spam filtering, medical diagnosis, and machine learning classification."
        )
        en_res = generate_audio_revision(
            AudioGenerateRequest(
                source_type="custom",
                title="Bayes Theorem Quick Podcast",
                chapter_title="Chapter 2: Probability",
                custom_text=en_text,
                revision_mode="podcast",
                duration_tier="short",
                language="en",
            ),
            current_student=user_a,
        )
        assert en_res["status"] == "success" and en_res["reused"] is False
        en_audio = en_res["audio"]
        created_ids.append(en_audio["id"])
        assert en_audio["has_audio_file"] is True and en_audio["file_size"] > 1000
        print(f"  [OK] 2. English podcast MP3 generated: provider={en_audio['tts_provider']}, ai={en_audio['ai_mode']}, bytes={en_audio['file_size']}")

        # 3. Duplicate prevention (SHA-256 content_hash)
        dup_res = generate_audio_revision(
            AudioGenerateRequest(
                source_type="custom",
                title="Bayes Theorem Quick Podcast Copy",
                chapter_title="Chapter 2: Probability",
                custom_text=en_text,
                revision_mode="podcast",
                duration_tier="short",
                language="en",
            ),
            current_student=user_a,
        )
        assert dup_res["status"] == "duplicate" and dup_res["reused"] is True
        assert dup_res["audio"]["id"] == en_audio["id"]
        print("  [OK] 3. SHA-256 audio deduplication prevented duplicate MP3 generation")

        # 4. Generate REAL Hindi exam-prep summary MP3 (short)
        hi_res = generate_audio_revision(
            AudioGenerateRequest(
                source_type="custom",
                title="Deadlock Hindi Revision",
                chapter_title="Chapter 4: Operating Systems",
                custom_text=(
                    "Deadlock is a state where processes wait indefinitely for resources. "
                    "Four Coffman conditions: Mutual Exclusion, Hold and Wait, No Preemption, Circular Wait."
                ),
                revision_mode="exam_prep",
                duration_tier="short",
                language="hi",
            ),
            current_student=user_a,
        )
        assert hi_res["status"] == "success"
        hi_audio = hi_res["audio"]
        created_ids.append(hi_audio["id"])
        assert hi_audio["has_audio_file"] is True and hi_audio["file_size"] > 1000
        print(f"  [OK] 4. Hindi exam-prep MP3 generated: provider={hi_audio['tts_provider']}, ai={hi_audio['ai_mode']}, bytes={hi_audio['file_size']}")

        # 5. Stream endpoint returns real FileResponse
        stream_resp = stream_audio_file(en_audio["id"], current_student=user_a)
        assert os.path.isfile(stream_resp.path) and stream_resp.media_type == "audio/mpeg"
        print("  [OK] 5. Authenticated MP3 stream endpoint verified (FileResponse audio/mpeg)")

        # 6. Bookmarks, save toggle, listening progress & history, chapter grouping
        toggle_save_audio(en_audio["id"], AudioSaveToggleRequest(is_saved=True), current_student=user_a)
        update_audio_progress(en_audio["id"], AudioProgressRequest(position_seconds=18.5, playback_speed=1.25, log_history=True), current_student=user_a)
        bm = create_audio_bookmark(en_audio["id"], AudioBookmarkRequest(position_seconds=12.0, label="Bayes Formula"), current_student=user_a)["bookmark"]

        saved_list = list_audio_library(saved_only=True, current_student=user_a)["items"]
        assert len(saved_list) == 1 and saved_list[0]["last_position_seconds"] == 18.5
        chapters = list_audio_chapters(current_student=user_a)["chapters"]
        assert len(chapters) == 2
        hist = list_playback_history(current_student=user_a)["history"]
        assert len(hist) == 1 and hist[0]["playback_speed"] == 1.25
        detail = get_audio_detail(en_audio["id"], current_student=user_a)["audio"]
        assert len(detail["bookmarks"]) == 1 and detail["bookmarks"][0]["label"] == "Bayes Formula"
        print("  [OK] 6. Save toggle, progress resume (18.5s @ 1.25x), bookmarks, chapters & history verified")

        # 7. Strict two-workspace isolation (User B sees ZERO of User A's audio)
        assert list_audio_library(current_student=user_b)["items"] == []
        assert list_audio_chapters(current_student=user_b)["chapters"] == []
        assert list_playback_history(current_student=user_b)["history"] == []
        _assert_404(lambda: get_audio_detail(en_audio["id"], current_student=user_b))
        _assert_404(lambda: stream_audio_file(en_audio["id"], current_student=user_b))
        _assert_404(lambda: toggle_save_audio(en_audio["id"], AudioSaveToggleRequest(is_saved=False), current_student=user_b))
        _assert_404(lambda: update_audio_progress(en_audio["id"], AudioProgressRequest(position_seconds=1.0), current_student=user_b))
        _assert_404(lambda: create_audio_bookmark(en_audio["id"], AudioBookmarkRequest(position_seconds=2.0, label="Hack"), current_student=user_b))
        _assert_404(lambda: delete_audio_bookmark(bm["id"], current_student=user_b))
        _assert_404(lambda: regenerate_audio_revision(en_audio["id"], AudioRegenerateRequest(revision_mode="summary"), current_student=user_b))
        _assert_404(lambda: delete_audio_revision(en_audio["id"], current_student=user_b))
        print("  [OK] 7. Strict workspace isolation verified (all cross-workspace reads/streams/edits/deletes -> 404)")

        # 8. Delete bookmark cleanly
        delete_audio_bookmark(bm["id"], current_student=user_a)
        assert len(get_audio_detail(en_audio["id"], current_student=user_a)["audio"]["bookmarks"]) == 0

        print("\n" + "=" * 74)
        print("  ALL AI AUDIO REVISION TESTS PASSED! SUCCESS")
        print("=" * 74)
    finally:
        if user_a:
            for aid in created_ids:
                try:
                    delete_audio_revision(aid, current_student=user_a)
                except Exception:
                    pass
        conn = get_db()
        cur = conn.cursor()
        ids = [u["id"] for u in (user_a, user_b) if u]
        if ids:
            ph = ", ".join(["?"] * len(ids))
            cur.execute(f"DELETE FROM students WHERE id IN ({ph})", tuple(ids))
            conn.commit()
        conn.close()


if __name__ == "__main__":
    run()
