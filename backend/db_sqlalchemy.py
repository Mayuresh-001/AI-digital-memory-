"""
SQLAlchemy Engine, Session Factory, and Health Check
====================================================
Reads DATABASE_URL from environment/.env:
- MySQL production: mysql+pymysql://user:password@host:3306/ai_digital_memory?charset=utf8mb4
- Local fallback:   sqlite:///.../data/digital_memory.db (when DATABASE_URL is unset)
"""

import os
from typing import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from .models import Base

DEFAULT_SQLITE_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "digital_memory.db"))


ROOT_ENV_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env"))


def load_root_env() -> None:
    """Load root .env into os.environ (UTF-8 BOM safe) and reject malformed DATABASE_URL lines."""
    if not os.path.isfile(ROOT_ENV_PATH):
        return
    with open(ROOT_ENV_PATH, "r", encoding="utf-8-sig") as f:
        for line_no, raw in enumerate(f, start=1):
            ln = raw.strip()
            if not ln or ln.startswith("#"):
                continue
            # Catch YAML-style "DATABASE_URL: mysql+pymysql://..." pasted from docker-compose.yml
            if ln.upper().startswith("DATABASE_URL:"):
                raise RuntimeError(
                    f"Malformed DATABASE_URL on line {line_no} of {ROOT_ENV_PATH}: "
                    "use dotenv syntax 'DATABASE_URL=mysql+pymysql://...' (with '=', not ':'). "
                    "Refusing to fall back to SQLite."
                )
            if "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            k = k.strip()
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                v = v[1:-1]
            # Strip inline comments only when preceded by whitespace and outside quotes
            if k and k not in os.environ:
                os.environ[k] = v


def _load_env_early():
    load_root_env()


_load_env_early()


def mask_database_url(raw_url: str) -> str:
    """Mask password inside a SQLAlchemy database URL for safe logging."""
    try:
        return make_url(raw_url).render_as_string(hide_password=True)
    except Exception:
        return "<invalid-database-url>"


def get_database_url() -> str:
    """Resolve DATABASE_URL from env / root .env without silently falling back on bad MySQL configs."""
    load_root_env()
    raw = os.environ.get("DATABASE_URL", "").strip()
    if raw:
        if "${" in raw:
            raise RuntimeError(
                "DATABASE_URL contains unexpanded template placeholders (e.g. '${MYSQL_USER:-...}'). "
                "Replace them in your root .env with actual MySQL credentials and use host 127.0.0.1:3306 "
                "when running Alembic/FastAPI outside Docker. Refusing to fall back to SQLite."
            )
        # Normalize mysql:// -> mysql+pymysql:// for PyMySQL driver
        if raw.startswith("mysql://"):
            raw = "mysql+pymysql://" + raw[len("mysql://"):]
        try:
            parsed = make_url(raw)
        except Exception as exc:
            raise RuntimeError(
                f"Invalid DATABASE_URL format: {exc}. Refusing to fall back to SQLite."
            ) from exc
        if parsed.get_backend_name() not in ("mysql", "sqlite", "postgresql"):
            raise RuntimeError(
                f"Unsupported DATABASE_URL dialect '{parsed.get_backend_name()}'. Refusing to fall back to SQLite."
            )
        return raw
    os.makedirs(os.path.dirname(DEFAULT_SQLITE_PATH), exist_ok=True)
    return f"sqlite:///{DEFAULT_SQLITE_PATH.replace(os.sep, '/')}"


def _build_engine():
    url = get_database_url()
    kwargs = {"pool_pre_ping": True, "future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_recycle"] = 1800
        kwargs["pool_size"] = 5
        kwargs["max_overflow"] = 10
    return url, create_engine(url, **kwargs)


DATABASE_URL = ""
engine = None
SessionLocal = None
try:
    DATABASE_URL, engine = _build_engine()
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
except RuntimeError:
    # Defer raising until DB/Alembic access so diagnostics can report clearly
    DATABASE_URL = os.environ.get("DATABASE_URL", "")
    engine = None
    SessionLocal = None


def get_sa_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a SQLAlchemy session."""
    if SessionLocal is None:
        # Re-raise the exact DATABASE_URL configuration error instead of failing cryptically
        get_database_url()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_sqlalchemy_schema():
    """Create missing tables safely without dropping or resetting existing data."""
    if engine is None:
        get_database_url()
    Base.metadata.create_all(bind=engine)


def get_masked_database_info() -> dict:
    """Return safe database health & dialect metadata (never exposes passwords)."""
    try:
        resolved_url = get_database_url()
    except RuntimeError as exc:
        return {
            "status": "error",
            "dialect": "unconfigured",
            "is_mysql": False,
            "target": "",
            "error": str(exc)[:260],
        }
    url = make_url(resolved_url)
    dialect = url.get_backend_name()
    target = url.database if dialect != "sqlite" else os.path.basename(url.database or "")
    try:
        if engine is None:
            raise RuntimeError("Database engine is not initialized.")
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            tables = inspect(conn).get_table_names()
        return {
            "status": "connected",
            "dialect": dialect,
            "is_mysql": dialect == "mysql",
            "target": target or "",
            "table_count": len(tables),
        }
    except Exception as exc:
        return {
            "status": "error",
            "dialect": dialect,
            "is_mysql": dialect == "mysql",
            "target": target or "",
            "error": str(exc)[:200],
        }
