import secrets
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel
from typing import Optional
from datetime import datetime
from ..database import get_db, hash_password, verify_password
from ..auth import (
    create_session,
    revoke_session,
    get_current_student,
    get_google_client_id,
    verify_google_id_token,
    extract_token_from_request,
    security,
)
from ..question_bank import QUESTIONS

router = APIRouter(prefix="/api/auth", tags=["Authentication"])

class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str
    subjects_interest: Optional[str] = ""
    study_goals: Optional[str] = "Master core concepts and improve exam retention"
    daily_target_minutes: Optional[int] = 60

class LoginRequest(BaseModel):
    email: str
    password: str

class GoogleAuthRequest(BaseModel):
    credential: str
    mode: Optional[str] = "login"
    subjects_interest: Optional[str] = ""

class ProfileUpdateRequest(BaseModel):
    name: str
    study_goals: Optional[str] = ""
    daily_target_minutes: Optional[int] = 60
    subjects_interest: Optional[str] = ""


def _serialize_student(row_or_dict) -> dict:
    d = dict(row_or_dict)
    return {
        "id": d["id"],
        "name": d["name"],
        "email": d["email"],
        "subjects_interest": d.get("subjects_interest") or "",
        "study_goals": d.get("study_goals") or "",
        "daily_target_minutes": d.get("daily_target_minutes") or 60,
        "auth_provider": d.get("auth_provider") or "local",
        "avatar_url": d.get("avatar_url") or "",
    }


def _seed_starter_data(cursor, student_id: int, subjects_interest: str = "", include_defaults: bool = True):
    interests = [s.strip() for s in (subjects_interest or "").split(",") if s.strip()]
    if not interests:
        if not include_defaults:
            return
        interests = ["Computer Science", "Mathematics"]
    colors = ["#2563eb", "#7c3aed", "#059669"]

    for idx, sub_name in enumerate(interests[:3]):
        code = (sub_name[:3].upper() if len(sub_name) >= 3 else "SUB") + "101"
        color = colors[idx % len(colors)]
        cursor.execute("""
        INSERT INTO subjects (student_id, name, code, color, description, attachments)
        VALUES (?, ?, ?, ?, ?, '[]')
        """, (student_id, sub_name, code, color, f"Core study module for {sub_name}"))
        sub_id = cursor.lastrowid

        cursor.execute("""
        INSERT INTO topics (student_id, subject_id, title, difficulty, notes, attachments)
        VALUES (?, ?, ?, 'Medium', ?, '[]')
        """, (student_id, sub_id, f"{sub_name} Fundamentals", f"Introductory concepts and study principles for {sub_name}."))
        topic_id = cursor.lastrowid

        # Seed 25 comprehensive quiz questions for this topic
        matching_q = [q for q in QUESTIONS if sub_name.lower() in q[0].lower()]
        selected_q = matching_q[:25] if len(matching_q) >= 20 else QUESTIONS[:25]
        for q_idx, item in enumerate(selected_q, start=1):
            q_text = item[1] if sub_name.lower() in item[0].lower() else f"[{sub_name} Concept {q_idx}] {item[1]}"
            cursor.execute("""
            INSERT INTO quiz_questions (topic_id, question_text, option_a, option_b, option_c, option_d, correct_option, explanation, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'system')
            """, (
                topic_id,
                q_text,
                item[2], item[3], item[4], item[5], item[6], item[7]
            ))
    # Never seed fake pre-scored study sessions for real student accounts;
    # dashboards must reflect only the authenticated student's actual activity.


@router.get("/config")
def get_auth_config():
    client_id = get_google_client_id()
    return {
        "status": "success",
        "google_client_id": client_id,
        "google_oauth_enabled": bool(client_id),
    }


@router.post("/register")
def register(req: RegisterRequest):
    conn = get_db()
    cursor = conn.cursor()
    email = req.email.lower().strip()
    cursor.execute("SELECT id, COALESCE(auth_provider, 'local') as auth_provider FROM students WHERE email = ?", (email,))
    existing = cursor.fetchone()
    if existing:
        conn.close()
        if existing["auth_provider"] == "google":
            detail = "An account with this email already exists via Google Sign-In. Please click 'Continue with Google' to sign in."
        else:
            detail = "A student with this email address already exists."
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=detail
        )

    hashed, salt = hash_password(req.password)
    cursor.execute("""
    INSERT INTO students (name, email, password_hash, salt, subjects_interest, study_goals, daily_target_minutes, auth_provider, avatar_url)
    VALUES (?, ?, ?, ?, ?, ?, ?, 'local', '')
    """, (
        req.name.strip(),
        email,
        hashed,
        salt,
        req.subjects_interest,
        req.study_goals,
        req.daily_target_minutes
    ))
    student_id = cursor.lastrowid

    _seed_starter_data(cursor, student_id, req.subjects_interest or "")

    conn.commit()
    conn.close()

    token = create_session(student_id)
    return {
        "status": "success",
        "message": "Student account registered successfully.",
        "token": token,
        "student": {
            "id": student_id,
            "name": req.name.strip(),
            "email": email,
            "subjects_interest": req.subjects_interest or "",
            "study_goals": req.study_goals,
            "daily_target_minutes": req.daily_target_minutes,
            "auth_provider": "local",
            "avatar_url": "",
        }
    }


@router.post("/google")
def google_auth(req: GoogleAuthRequest):
    """Sign in or create a student account via a verified Google ID token."""
    google_profile = verify_google_id_token(req.credential, get_google_client_id())
    google_sub = google_profile["sub"]
    email = google_profile["email"]
    name = google_profile["name"]
    avatar_url = google_profile["picture"]

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM students WHERE google_sub = ?", (google_sub,))
    student = cursor.fetchone()
    if not student:
        cursor.execute("SELECT * FROM students WHERE email = ?", (email,))
        student = cursor.fetchone()

    is_new_account = False
    if student:
        existing = dict(student)
        existing_sub = (existing.get("google_sub") or "").strip()
        if existing_sub and existing_sub != google_sub:
            conn.close()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This email address is already linked to a different Google account."
            )
        student_id = existing["id"]
        prev_provider = existing.get("auth_provider") or "local"
        if prev_provider == "local":
            new_provider = "local+google"
        elif prev_provider in ("google", "local+google"):
            new_provider = prev_provider
        else:
            new_provider = "google"

        updated_avatar = avatar_url or existing.get("avatar_url") or ""
        updated_name = existing.get("name") or name
        cursor.execute("""
        UPDATE students
        SET google_sub = ?, auth_provider = ?, avatar_url = ?, name = ?
        WHERE id = ?
        """, (google_sub, new_provider, updated_avatar, updated_name, student_id))
        conn.commit()
        cursor.execute("SELECT * FROM students WHERE id = ?", (student_id,))
        student_row = cursor.fetchone()
    else:
        is_new_account = True
        random_secret = secrets.token_urlsafe(32)
        hashed, salt = hash_password(random_secret)
        # Never seed demo/shared starter subjects or fake study sessions into new Google accounts.
        # Only create starter subjects if the user explicitly typed interests during sign-up.
        subjects_interest = (req.subjects_interest or "").strip()
        study_goals = "Master core concepts and improve exam retention"

        cursor.execute("""
        INSERT INTO students
        (name, email, password_hash, salt, subjects_interest, study_goals, daily_target_minutes, auth_provider, google_sub, avatar_url)
        VALUES (?, ?, ?, ?, ?, ?, 60, 'google', ?, ?)
        """, (name, email, hashed, salt, subjects_interest, study_goals, google_sub, avatar_url))
        student_id = cursor.lastrowid
        if subjects_interest:
            _seed_starter_data(cursor, student_id, subjects_interest, include_defaults=False)
        conn.commit()
        cursor.execute("SELECT * FROM students WHERE id = ?", (student_id,))
        student_row = cursor.fetchone()

    student_data = _serialize_student(student_row)
    conn.close()

    token = create_session(student_id)
    message = (
        f"Account created with Google! Welcome, {student_data['name']}."
        if is_new_account
        else f"Signed in with Google as {student_data['name']}."
    )
    return {
        "status": "success",
        "message": message,
        "token": token,
        "is_new_account": is_new_account,
        "student": student_data,
    }

@router.post("/login")
def login(req: LoginRequest):
    conn = get_db()
    cursor = conn.cursor()
    email = req.email.lower().strip()
    cursor.execute("SELECT * FROM students WHERE email = ?", (email,))
    student = cursor.fetchone()

    if not student:
        conn.close()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password."
        )

    if not verify_password(req.password, student["password_hash"], student["salt"]):
        auth_provider = student["auth_provider"] if "auth_provider" in student.keys() else "local"
        conn.close()
        if auth_provider == "google":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="This account was created with Google Sign-In. Please click 'Continue with Google' to log in."
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password."
        )

    student_id = student["id"]
    token = create_session(student_id)
    student_data = _serialize_student(student)
    conn.close()

    return {
        "status": "success",
        "message": "Logged in successfully.",
        "token": token,
        "student": student_data
    }

@router.post("/demo-login")
def demo_login():
    """Convenient 1-click login into demo student Alex Chen"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM students WHERE email = 'alex.student@example.com'")
    student = cursor.fetchone()
    if not student:
        conn.close()
        raise HTTPException(status_code=404, detail="Demo student not found. Please restart server.")

    token = create_session(student["id"])
    student_data = _serialize_student(student)
    conn.close()

    return {
        "status": "success",
        "message": "Logged in as Demo Student (Alex Chen).",
        "token": token,
        "student": student_data
    }

@router.post("/logout")
def logout(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    current_student: dict = Depends(get_current_student)
):
    token = extract_token_from_request(request, credentials)
    if token:
        revoke_session(token)
    return {"status": "success", "message": "Logged out successfully."}

@router.get("/me")
def get_profile(current_student: dict = Depends(get_current_student)):
    return {"status": "success", "student": current_student}

@router.put("/profile")
def update_profile(req: ProfileUpdateRequest, current_student: dict = Depends(get_current_student)):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    UPDATE students 
    SET name = ?, study_goals = ?, daily_target_minutes = ?, subjects_interest = ?
    WHERE id = ?
    """, (req.name.strip(), req.study_goals, req.daily_target_minutes, req.subjects_interest, current_student["id"]))
    conn.commit()
    conn.close()

    return {"status": "success", "message": "Profile updated successfully."}
