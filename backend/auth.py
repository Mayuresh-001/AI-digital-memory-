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
from .workspace import ensure_student_workspace

security = HTTPBearer(auto_error=False)

import jwt
from jwt import InvalidTokenError, ExpiredSignatureError

VALID_GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")
JWT_ALGORITHM = "HS256"
_SECRET_FILE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", ".jwt_secret"))


def get_jwt_secret() -> str:
    """Return persistent JWT signing secret from env/.env or a local persisted key file."""
    env_secret = os.environ.get("JWT_SECRET_KEY", "").strip()
    if env_secret:
        return env_secret
    os.makedirs(os.path.dirname(_SECRET_FILE), exist_ok=True)
    if os.path.isfile(_SECRET_FILE):
        try:
            stored = open(_SECRET_FILE, "r", encoding="utf-8").read().strip()
            if len(stored) >= 32:
                return stored
        except OSError:
            pass
    generated = secrets.token_urlsafe(48)
    try:
        with open(_SECRET_FILE, "w", encoding="utf-8") as f:
            f.write(generated)
    except OSError:
        pass
    return generated


def get_access_token_expire_hours() -> int:
    try:
        return max(1, min(720, int(os.environ.get("ACCESS_TOKEN_EXPIRE_HOURS", "168"))))
    except ValueError:
        return 168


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
    """Issue a signed HS256 JWT bound to both student_id (sub) and unique workspace_id (wid)."""
    jti = secrets.token_urlsafe(24)
    now = datetime.utcnow()
    ttl_hours = get_access_token_expire_hours()
    expires_at = now + timedelta(hours=ttl_hours)

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT name, email FROM students WHERE id = ?", (student_id,))
    st_row = cursor.fetchone()
    ws = ensure_student_workspace(
        cursor,
        student_id,
        name=(st_row["name"] if st_row else ""),
        email=(st_row["email"] if st_row else ""),
    )
    cursor.execute("""
    INSERT INTO sessions (token, student_id, expires_at)
    VALUES (?, ?, ?)
    """, (jti, student_id, expires_at.strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    conn.close()

    payload = {
        "sub": str(student_id),
        "wid": int(ws["id"]),
        "wuid": ws["workspace_uid"],
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "type": "access",
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm=JWT_ALGORITHM)


def _resolve_session_key(token: str) -> str:
    """Extract DB session key (jti for signed JWTs, or legacy opaque token)."""
    if not token:
        return ""
    if token.count(".") == 2:
        try:
            payload = jwt.decode(token, get_jwt_secret(), algorithms=[JWT_ALGORITHM])
            return str(payload.get("jti") or "")
        except InvalidTokenError:
            return ""
    return token


def revoke_session(token: str):
    session_key = _resolve_session_key(token)
    if not session_key:
        return
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM sessions WHERE token = ?", (session_key,))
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

    session_key = token
    expected_student_id = None
    expected_workspace_id = None
    if token.count(".") == 2:
        try:
            payload = jwt.decode(token, get_jwt_secret(), algorithms=[JWT_ALGORITHM])
            if payload.get("type") not in (None, "access"):
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type.")
            session_key = str(payload.get("jti") or "")
            if not session_key:
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session token.")
            raw_sub = str(payload.get("sub") or "").strip()
            if not raw_sub.isdigit():
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token subject.")
            expected_student_id = int(raw_sub)
            if payload.get("wid") is not None:
                expected_workspace_id = int(payload["wid"])
        except ExpiredSignatureError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session has expired. Please log in again."
            ) from exc
        except (InvalidTokenError, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token. Please log in again."
            ) from exc

    conn = get_db()
    cursor = conn.cursor()
    if expected_student_id is not None:
        cursor.execute("""
        SELECT s.id, s.name, s.email, s.subjects_interest, s.study_goals, s.daily_target_minutes,
               COALESCE(s.auth_provider, 'local') as auth_provider,
               COALESCE(s.google_sub, '') as google_sub,
               COALESCE(s.avatar_url, '') as avatar_url,
               sess.expires_at
        FROM sessions sess
        JOIN students s ON sess.student_id = s.id
        WHERE sess.token = ? AND s.id = ?
        """, (session_key, expected_student_id))
    else:
        cursor.execute("""
        SELECT s.id, s.name, s.email, s.subjects_interest, s.study_goals, s.daily_target_minutes,
               COALESCE(s.auth_provider, 'local') as auth_provider,
               COALESCE(s.google_sub, '') as google_sub,
               COALESCE(s.avatar_url, '') as avatar_url,
               sess.expires_at
        FROM sessions sess
        JOIN students s ON sess.student_id = s.id
        WHERE sess.token = ?
        """, (session_key,))
    row = cursor.fetchone()

    if not row:
        conn.close()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session invalid or expired. Please log in again."
        )

    # Check expiration (UTC for JWT sessions, compatible with existing timestamps)
    expires_at = datetime.strptime(row["expires_at"], "%Y-%m-%d %H:%M:%S")
    if datetime.utcnow() > expires_at:
        cursor.execute("DELETE FROM sessions WHERE token = ?", (session_key,))
        conn.commit()
        conn.close()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has expired. Please log in again."
        )

    student = dict(row)
    ws = ensure_student_workspace(
        cursor,
        student["id"],
        name=student.get("name", ""),
        email=student.get("email", ""),
    )
    conn.commit()
    conn.close()

    if expected_workspace_id is not None and int(ws["id"]) != expected_workspace_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Workspace mismatch for this session token. Please log in again."
        )

    student["workspace_id"] = int(ws["id"])
    student["workspace_uid"] = ws["workspace_uid"]
    student["workspace_name"] = ws["name"]
    student["workspace_is_demo"] = bool(ws["is_demo"])
    return student
