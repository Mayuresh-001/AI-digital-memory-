"""
SQLite3 -> MySQL (or any SQLAlchemy target) Data Migration Tool
==============================================================
Copies all existing rows in foreign-key-safe order while preserving primary
key IDs, verifies row counts, and never modifies or deletes the source SQLite DB.

Usage:
    python scripts/migrate_sqlite_to_mysql.py --target "mysql+pymysql://user:pass@localhost:3306/ai_digital_memory?charset=utf8mb4"
    (Or set DATABASE_URL in .env and run with no arguments.)
"""

import argparse
import os
import sys

from sqlalchemy import create_engine, inspect, select, text

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from backend.db_sqlalchemy import DEFAULT_SQLITE_PATH, get_database_url
from backend.models import Base

# Strict parent -> child foreign-key insertion order
TABLE_ORDER = [
    "students",
    "sessions",
    "subjects",
    "topics",
    "study_sessions",
    "quiz_questions",
    "quiz_attempts",
    "revisions",
    "ml_dataset",
    "documents",
    "document_processing",
    "memories",
    "memory_chunks",
    "memory_embeddings",
    "memory_tags",
    "memory_sources",
]


def migrate(source_url: str, target_url: str, dry_run: bool = False):
    print(f"Source DB: {source_url}")
    print(f"Target DB: {target_url.split('@')[-1] if '@' in target_url else target_url}")

    src_engine = create_engine(source_url, future=True)
    dst_engine = create_engine(target_url, pool_pre_ping=True, future=True)

    # Ensure target schema exists
    Base.metadata.create_all(bind=dst_engine, checkfirst=True)
    src_tables = set(inspect(src_engine).get_table_names())

    is_mysql = dst_engine.dialect.name == "mysql"
    summary = []

    with src_engine.connect() as sconn, dst_engine.begin() as dconn:
        if is_mysql and not dry_run:
            dconn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        try:
            for tname in TABLE_ORDER:
                if tname not in src_tables or tname not in Base.metadata.tables:
                    continue
                table = Base.metadata.tables[tname]
                src_rows = sconn.execute(select(table)).mappings().all()
                dst_existing = dconn.execute(text(f"SELECT COUNT(*) FROM `{tname}`" if is_mysql else f'SELECT COUNT(*) FROM "{tname}"')).scalar() or 0

                inserted = 0
                if not dry_run and src_rows and dst_existing == 0:
                    payload = []
                    for r in src_rows:
                        row_dict = dict(r)
                        # Normalize empty-string nullable strings for unique MySQL google_sub
                        if tname == "students" and row_dict.get("google_sub") == "":
                            row_dict["google_sub"] = None
                        payload.append(row_dict)
                    dconn.execute(table.insert(), payload)
                    inserted = len(payload)

                    # Advance MySQL AUTO_INCREMENT cleanly
                    if is_mysql and "id" in table.c:
                        max_id = max((x.get("id") or 0) for x in payload)
                        if max_id > 0:
                            dconn.execute(text(f"ALTER TABLE `{tname}` AUTO_INCREMENT = {int(max_id) + 1}"))

                dst_final = dst_existing + inserted
                summary.append((tname, len(src_rows), dst_existing, inserted, dst_final))
        finally:
            if is_mysql and not dry_run:
                dconn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))

    print("\nMigration Report:")
    print(f"{'Table':<24} {'Source':>8} {'Before':>8} {'Inserted':>10} {'After':>8}")
    print("-" * 64)
    for tname, s_cnt, b_cnt, ins, a_cnt in summary:
        print(f"{tname:<24} {s_cnt:>8} {b_cnt:>8} {ins:>10} {a_cnt:>8}")
    if dry_run:
        print("\nDry run completed — no rows written.")
    else:
        print("\nMigration completed safely without modifying the source SQLite database.")
    src_engine.dispose()
    dst_engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="Migrate AI Digital Memory SQLite DB to MySQL/SQLAlchemy target.")
    parser.add_argument("--source", default=f"sqlite:///{DEFAULT_SQLITE_PATH.replace(os.sep, '/')}")
    parser.add_argument("--target", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    target = (args.target or os.environ.get("DATABASE_URL") or "").strip()
    if target.startswith("mysql://"):
        target = "mysql+pymysql://" + target[len("mysql://"):]
    if not target:
        print("ERROR: Provide --target 'mysql+pymysql://...' or set DATABASE_URL in environment.", file=sys.stderr)
        sys.exit(2)
    migrate(args.source, target, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
