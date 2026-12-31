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


def _load_env_early():
    env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env"))
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for raw in f:
                ln = raw.strip()
                if not ln or ln.startswith("#") or "=" not in ln:
                    continue
                k, v = ln.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except OSError:
        pass


_load_env_early()


def get_database_url() -> str:
    raw = os.environ.get("DATABASE_URL", "").strip()
    if raw:
        # Normalize mysql:// -> mysql+pymysql:// for PyMySQL driver
        if raw.startswith("mysql://"):
            raw = "mysql+pymysql://" + raw[len("mysql://"):]
        return raw
    os.makedirs(os.path.dirname(DEFAULT_SQLITE_PATH), exist_ok=True)
    return f"sqlite:///{DEFAULT_SQLITE_PATH.replace(os.sep, '/')}"


DATABASE_URL = get_database_url()

engine_kwargs = {"pool_pre_ping": True, "future": True}
if DATABASE_URL.startswith("sqlite"):
    engine_kwargs["connect_args"] = {"check_same_thread": False}
else:
    engine_kwargs["pool_recycle"] = 1800
    engine_kwargs["pool_size"] = 5
    engine_kwargs["max_overflow"] = 10

engine = create_engine(DATABASE_URL, **engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_sa_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_sqlalchemy_schema():
    """Create missing tables safely without dropping or resetting existing data."""
    Base.metadata.create_all(bind=engine)


def get_masked_database_info() -> dict:
    """Return safe database health & dialect metadata (never exposes passwords)."""
    url = make_url(DATABASE_URL)
    dialect = url.get_backend_name()
    target = url.database if dialect != "sqlite" else os.path.basename(url.database or "")
    try:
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
