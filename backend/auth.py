import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from fastapi import HTTPException, Security, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from .database import get_db

security = HTTPBearer(auto_error=False)

VALID_GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")


def load_env_file():
    """Load key=value pairs from project-root .env into os.environ (without overwriting existing vars)."""
    env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env"))
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except OSError:
        pass


load_env_file()


def get_google_client_id() -> str:
    return os.environ.get("GOOGLE_CLIENT_ID", "").strip()


def extract_token_from_request(
    request: Request,
    credentials: HTTPAuthorizationCredentials = None
) -> str | None:
    if credentials and credentials.credentials:
        return credentials.credentials
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip() or None
    return request.headers.get("X-Session-Token") or request.query_params.get("token")


def verify_google_id_token(credential: str, expected_client_id: str) -> dict:
    """Verify a Google Identity Services ID token (JWT).

    Prefers the official `google-auth` library when installed, and falls back to
    Google's official OAuth2 `tokeninfo` verification endpoint using stdlib urllib.
    """
    if not credential or not credential.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing Google authorization credential."
        )
    if not expected_client_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Sign-In is not configured on the server. Set the GOOGLE_CLIENT_ID environment variable."
        )

    token = credential.strip()
    idinfo = None

    try:
        from google.oauth2 import id_token as google_id_token
        from google.auth.transport import requests as google_requests

        idinfo = google_id_token.verify_oauth2_token(
            token,
            google_requests.Request(),
            expected_client_id
        )
    except ImportError:
        # Fallback: verify directly via Google's official tokeninfo endpoint
        query = urllib.parse.urlencode({"id_token": token})
        url = f"https://oauth2.googleapis.com/tokeninfo?{query}"
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                idinfo = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired Google ID token."
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not reach Google to verify your sign-in token."
            ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Google ID token."
        ) from exc

    if not isinstance(idinfo, dict):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google ID token payload."
        )

    if idinfo.get("iss") not in VALID_GOOGLE_ISSUERS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google token issuer is invalid."
        )

    if idinfo.get("aud") != expected_client_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google token audience does not match this application."
        )

    exp_raw = idinfo.get("exp")
    if exp_raw is not None:
        try:
            if int(exp_raw) < int(time.time()):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Google ID token has expired. Please sign in again."
                )
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Google token expiration claim."
            ) from exc

    email_verified = idinfo.get("email_verified")
    if email_verified not in (True, "true", "True", 1, "1"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your Google email address must be verified to sign in."
        )

    sub = (idinfo.get("sub") or "").strip()
    email = (idinfo.get("email") or "").lower().strip()
    if not sub or not email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google token is missing required profile claims."
        )

    return {
        "sub": sub,
        "email": email,
        "name": (idinfo.get("name") or email.split("@")[0]).strip(),
        "picture": (idinfo.get("picture") or "").strip(),
    }

def create_session(student_id: int) -> str:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now() + timedelta(days=7)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO sessions (token, student_id, expires_at)
    VALUES (?, ?, ?)
    """, (token, student_id, expires_at.strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    conn.close()
    return token

def revoke_session(token: str):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM sessions WHERE token = ?", (token,))
    conn.commit()
    conn.close()

def get_current_student(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Security(security)
) -> dict:
    token = extract_token_from_request(request, credentials)

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please log in."
        )

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT s.id, s.name, s.email, s.subjects_interest, s.study_goals, s.daily_target_minutes,
           COALESCE(s.auth_provider, 'local') as auth_provider,
           COALESCE(s.google_sub, '') as google_sub,
           COALESCE(s.avatar_url, '') as avatar_url,
           sess.expires_at
    FROM sessions sess
    JOIN students s ON sess.student_id = s.id
    WHERE sess.token = ?
    """, (token,))
    row = cursor.fetchone()

    if not row:
        conn.close()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session invalid or expired. Please log in again."
        )

    # Check expiration
    expires_at = datetime.strptime(row["expires_at"], "%Y-%m-%d %H:%M:%S")
    if datetime.now() > expires_at:
        cursor.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()
        conn.close()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has expired. Please log in again."
        )

    student = dict(row)
    conn.close()
    return student
