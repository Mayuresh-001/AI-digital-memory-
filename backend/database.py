import sqlite3
import os
import re
import hashlib
import json
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, unquote, urlparse

DB_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data"))
DB_PATH = os.path.join(DB_DIR, "digital_memory.db")


def _load_env_file_db():
    env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env"))
    if not os.path.isfile(env_path):
        return
    with open(env_path, "r", encoding="utf-8-sig") as f:
        for line_no, raw in enumerate(f, start=1):
            ln = raw.strip()
            if not ln or ln.startswith("#"):
                continue
            if ln.upper().startswith("DATABASE_URL:"):
                raise RuntimeError(
                    f"Malformed DATABASE_URL on line {line_no} of {env_path}: "
                    "use dotenv syntax 'DATABASE_URL=mysql+pymysql://...' (with '=', not ':'). "
                    "Refusing to fall back to SQLite."
                )
            if "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                v = v[1:-1]
            if k and k not in os.environ:
                os.environ[k] = v


_load_env_file_db()


def _translate_sqlite_to_mysql(sql: str, has_params: bool = False) -> str:
    """Translate lightweight SQLite idioms to MySQL 8 equivalents when DATABASE_URL is MySQL."""
    s = sql.strip()
    if s.upper().startswith("PRAGMA "):
        return "SET FOREIGN_KEY_CHECKS = 1"
    s = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT IGNORE INTO", s, flags=re.I)
    s = re.sub(r"\bINSERT\s+OR\s+REPLACE\s+INTO\b", "REPLACE INTO", s, flags=re.I)
    s = re.sub(r"GROUP_CONCAT\(\s*([^,)]+)\s*,\s*'([^']*)'\s*\)", r"GROUP_CONCAT(\1 SEPARATOR '\2')", s, flags=re.I)
    if has_params:
        s = s.replace("%", "%%")
    s = s.replace("?", "%s")
    return s


def _normalize_mysql_value(val):
    """Normalize MySQL date/datetime values to ISO strings matching sqlite3.Row semantics."""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    return val


class _MySQLCompatRow(dict):
    """Row supporting both dict key lookup (`row['col']`) and index lookup (`row[0]`) like sqlite3.Row."""
    def __init__(self, columns, values):
        norm = tuple(_normalize_mysql_value(v) for v in values)
        super().__init__(zip(columns, norm))
        self._values = norm

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class _MySQLCompatCursor:
    def __init__(self, raw_cursor):
        self._cur = raw_cursor

    def execute(self, sql: str, params=()):
        has_params = bool(params)
        translated = _translate_sqlite_to_mysql(sql, has_params=has_params)
        if has_params:
            self._cur.execute(translated, tuple(params))
        else:
            self._cur.execute(translated)
        return self

    def _wrap(self, row):
        if row is None:
            return None
        cols = [d[0] for d in (self._cur.description or [])]
        return _MySQLCompatRow(cols, row)

    def fetchone(self):
        return self._wrap(self._cur.fetchone())

    def fetchall(self):
        rows = self._cur.fetchall() or []
        cols = [d[0] for d in (self._cur.description or [])]
        return [_MySQLCompatRow(cols, r) for r in rows]

    @property
    def lastrowid(self):
        return self._cur.lastrowid

    @property
    def rowcount(self):
        return self._cur.rowcount

    def close(self):
        return self._cur.close()


class _MySQLCompatConnection:
    def __init__(self, raw_conn):
        self._conn = raw_conn

    def cursor(self):
        return _MySQLCompatCursor(self._conn.cursor())

    def execute(self, sql: str, params=()):
        return self.cursor().execute(sql, params)

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()

    def close(self):
        return self._conn.close()


def is_mysql_configured() -> bool:
    url = os.environ.get("DATABASE_URL", "").strip().lower()
    return url.startswith("mysql://") or url.startswith("mysql+pymysql://")


def get_db():
    """Return a database connection — MySQL when DATABASE_URL is MySQL, else local SQLite3."""
    if is_mysql_configured():
        import pymysql  # type: ignore

        raw_url = os.environ.get("DATABASE_URL", "").strip()
        if raw_url.startswith("mysql+pymysql://"):
            raw_url = "mysql://" + raw_url[len("mysql+pymysql://"):]
        parsed = urlparse(raw_url)
        qs = parse_qs(parsed.query)
        raw_conn = pymysql.connect(
            host=parsed.hostname or "127.0.0.1",
            port=parsed.port or 3306,
            user=unquote(parsed.username or "root"),
            password=unquote(parsed.password or ""),
            database=(parsed.path or "").lstrip("/"),
            charset=(qs.get("charset", ["utf8mb4"])[0]),
            autocommit=False,
            connect_timeout=10,
        )
        return _MySQLCompatConnection(raw_conn)

    os.makedirs(DB_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn

def hash_password(password: str, salt: str = None) -> tuple[str, str]:
    if not salt:
        salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt.encode('utf-8'),
        100000
    )
    return dk.hex(), salt

def verify_password(password: str, hashed: str, salt: str) -> bool:
    dk, _ = hash_password(password, salt)
    return dk == hashed

def init_db():
    if is_mysql_configured():
        # On MySQL, schema management belongs exclusively to SQLAlchemy ORM / Alembic.
        from backend.db_sqlalchemy import init_sqlalchemy_schema
        init_sqlalchemy_schema()
        return

    conn = get_db()
    cursor = conn.cursor()

    # Students table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS students (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        salt TEXT NOT NULL,
        subjects_interest TEXT DEFAULT '',
        study_goals TEXT DEFAULT 'Master core topics and excel in upcoming exams',
        daily_target_minutes INTEGER DEFAULT 60,
        auth_provider TEXT DEFAULT 'local',
        google_sub TEXT,
        avatar_url TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # Active auth tokens / sessions
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY,
        student_id INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        expires_at TIMESTAMP NOT NULL,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
    );
    """)

    # Subjects table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS subjects (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        code TEXT DEFAULT '',
        color TEXT DEFAULT '#2563eb',
        description TEXT DEFAULT '',
        attachments TEXT DEFAULT '[]',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
    );
    """)

    # Topics table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS topics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        subject_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        difficulty TEXT CHECK(difficulty IN ('Easy', 'Medium', 'Hard')) DEFAULT 'Medium',
        notes TEXT DEFAULT '',
        attachments TEXT DEFAULT '[]',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
    );
    """)

    # Study Sessions / Memory records
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS study_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        topic_id INTEGER NOT NULL,
        study_date DATE NOT NULL,
        duration_minutes INTEGER NOT NULL DEFAULT 45,
        difficulty TEXT CHECK(difficulty IN ('Easy', 'Medium', 'Hard')) DEFAULT 'Medium',
        quiz_score REAL DEFAULT NULL,
        mistakes_count INTEGER DEFAULT 0,
        revisions_count INTEGER DEFAULT 0,
        notes TEXT DEFAULT '',
        outcome TEXT CHECK(outcome IN ('retained', 'needs_revision', 'pending')) DEFAULT 'pending',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (topic_id) REFERENCES topics(id) ON DELETE CASCADE
    );
    """)

    # Quiz Questions
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS quiz_questions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        topic_id INTEGER NOT NULL,
        question_text TEXT NOT NULL,
        option_a TEXT NOT NULL,
        option_b TEXT NOT NULL,
        option_c TEXT NOT NULL,
        option_d TEXT NOT NULL,
        correct_option TEXT CHECK(correct_option IN ('A', 'B', 'C', 'D')) NOT NULL,
        explanation TEXT DEFAULT '',
        created_by TEXT DEFAULT 'system',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (topic_id) REFERENCES topics(id) ON DELETE CASCADE
    );
    """)

    # Quiz Attempts
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS quiz_attempts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        topic_id INTEGER NOT NULL,
        score REAL NOT NULL,
        total_questions INTEGER NOT NULL,
        correct_count INTEGER NOT NULL,
        mistakes_count INTEGER NOT NULL,
        answers_json TEXT NOT NULL,
        taken_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (topic_id) REFERENCES topics(id) ON DELETE CASCADE
    );
    """)

    # Revision Logs
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        topic_id INTEGER NOT NULL,
        revision_date DATE NOT NULL,
        notes TEXT DEFAULT '',
        retention_score_prior REAL,
        outcome TEXT DEFAULT 'revised',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (topic_id) REFERENCES topics(id) ON DELETE CASCADE
    );
    """)

    # Labeled Training Dataset for ML Models
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS ml_dataset (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        days_since_last_study REAL NOT NULL,
        latest_quiz_score REAL NOT NULL,
        mistakes_count INTEGER NOT NULL,
        revisions_count INTEGER NOT NULL,
        study_duration_minutes INTEGER NOT NULL,
        difficulty_level INTEGER NOT NULL, -- 1: Easy, 2: Medium, 3: Hard
        needs_revision INTEGER NOT NULL,   -- 0: Retained, 1: Needs Revision
        source TEXT DEFAULT 'historical'
    );
    """)

    # -------------------------------------------------------------------------
    # AI DIGITAL MEMORY ENGINE TABLES (Student-Isolated Knowledge Graph)
    # Note: Built on existing SQLite3 architecture (same DB as rest of app).
    # -------------------------------------------------------------------------
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        subject_id INTEGER,
        topic_id INTEGER,
        semester TEXT DEFAULT '',
        original_filename TEXT NOT NULL,
        stored_path TEXT NOT NULL,
        mime_type TEXT DEFAULT 'application/octet-stream',
        file_size INTEGER NOT NULL DEFAULT 0,
        file_ext TEXT DEFAULT '',
        file_hash TEXT DEFAULT '',
        extracted_text TEXT DEFAULT '',
        summary TEXT DEFAULT '',
        key_concepts_json TEXT DEFAULT '[]',
        definitions_json TEXT DEFAULT '[]',
        formulas_json TEXT DEFAULT '[]',
        uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE SET NULL,
        FOREIGN KEY (topic_id) REFERENCES topics(id) ON DELETE SET NULL
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS document_processing (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id INTEGER NOT NULL,
        student_id INTEGER NOT NULL,
        status TEXT CHECK(status IN ('pending', 'processing', 'completed', 'failed')) NOT NULL DEFAULT 'pending',
        extractor_used TEXT DEFAULT '',
        char_count INTEGER DEFAULT 0,
        chunk_count INTEGER DEFAULT 0,
        memory_count INTEGER DEFAULT 0,
        error_message TEXT DEFAULT '',
        started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        completed_at TIMESTAMP,
        FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        subject_id INTEGER,
        topic_id INTEGER,
        semester TEXT DEFAULT '',
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        summary TEXT DEFAULT '',
        memory_type TEXT CHECK(memory_type IN ('Notes', 'Concepts', 'Formulas', 'Important Questions', 'Personal Study Insights')) NOT NULL DEFAULT 'Notes',
        source_type TEXT DEFAULT 'manual',
        study_date DATE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE SET NULL,
        FOREIGN KEY (topic_id) REFERENCES topics(id) ON DELETE SET NULL
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS memory_chunks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        memory_id INTEGER,
        document_id INTEGER,
        chunk_index INTEGER NOT NULL DEFAULT 0,
        chunk_label TEXT DEFAULT '',
        content TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (memory_id) REFERENCES memories(id) ON DELETE CASCADE,
        FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS memory_embeddings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        target_type TEXT CHECK(target_type IN ('memory', 'chunk')) NOT NULL,
        target_id INTEGER NOT NULL,
        model_name TEXT NOT NULL DEFAULT 'local-tfidf-hash-384-v1',
        dimensions INTEGER NOT NULL DEFAULT 384,
        vector_json TEXT NOT NULL,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        UNIQUE(student_id, target_type, target_id)
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS memory_tags (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        memory_id INTEGER NOT NULL,
        tag TEXT NOT NULL,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (memory_id) REFERENCES memories(id) ON DELETE CASCADE,
        UNIQUE(memory_id, tag)
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS memory_sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        memory_id INTEGER NOT NULL,
        document_id INTEGER,
        session_id INTEGER,
        source_label TEXT DEFAULT '',
        excerpt TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (memory_id) REFERENCES memories(id) ON DELETE CASCADE,
        FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
        FOREIGN KEY (session_id) REFERENCES study_sessions(id) ON DELETE SET NULL
    );
    """)

    # Performance & Isolation Indexes
    for idx_sql in [
        "CREATE INDEX IF NOT EXISTS idx_memories_student ON memories(student_id)",
        "CREATE INDEX IF NOT EXISTS idx_memories_subject ON memories(student_id, subject_id)",
        "CREATE INDEX IF NOT EXISTS idx_documents_student ON documents(student_id)",
        "CREATE INDEX IF NOT EXISTS idx_chunks_student ON memory_chunks(student_id)",
        "CREATE INDEX IF NOT EXISTS idx_embeddings_student ON memory_embeddings(student_id, target_type)",
        "CREATE INDEX IF NOT EXISTS idx_tags_memory ON memory_tags(memory_id)",
        "CREATE INDEX IF NOT EXISTS idx_sources_memory ON memory_sources(memory_id)",
    ]:
        cursor.execute(idx_sql)

    # Safe Schema Migrations for Attachments, Google OAuth & Document Deduplication
    try:
        cursor.execute("ALTER TABLE subjects ADD COLUMN attachments TEXT DEFAULT '[]'")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE topics ADD COLUMN attachments TEXT DEFAULT '[]'")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE documents ADD COLUMN file_hash TEXT DEFAULT ''")
    except sqlite3.OperationalError:
        pass
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_documents_file_hash ON documents(student_id, file_hash)")
    for col_sql in [
        "ALTER TABLE students ADD COLUMN auth_provider TEXT DEFAULT 'local'",
        "ALTER TABLE students ADD COLUMN google_sub TEXT",
        "ALTER TABLE students ADD COLUMN avatar_url TEXT DEFAULT ''",
    ]:
        try:
            cursor.execute(col_sql)
        except sqlite3.OperationalError:
            pass

    cursor.execute("""
    CREATE UNIQUE INDEX IF NOT EXISTS idx_students_google_sub
    ON students(google_sub)
    WHERE google_sub IS NOT NULL AND google_sub != ''
    """)

    # Multi-tenant workspaces table (SQLite mirror of Alembic migration 0003)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS workspaces (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        workspace_uid TEXT UNIQUE NOT NULL,
        owner_student_id INTEGER UNIQUE NOT NULL,
        name TEXT NOT NULL,
        is_demo INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (owner_student_id) REFERENCES students(id) ON DELETE CASCADE
    );
    """)
    for tbl in (
        "subjects", "topics", "study_sessions", "quiz_attempts", "revisions",
        "documents", "document_processing", "memories", "memory_chunks",
        "memory_embeddings", "memory_tags", "memory_sources",
    ):
        try:
            cursor.execute(f"ALTER TABLE {tbl} ADD COLUMN workspace_id INTEGER")
        except sqlite3.OperationalError:
            pass
        cursor.execute(f"CREATE INDEX IF NOT EXISTS ix_{tbl}_workspace_id ON {tbl}(workspace_id)")

    # AI Audio Revision & Personal Knowledge Library tables (SQLite mirror of Alembic migration 0004)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS audio_revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        workspace_id INTEGER,
        subject_id INTEGER,
        topic_id INTEGER,
        document_id INTEGER,
        memory_id INTEGER,
        chapter_title TEXT DEFAULT '',
        title TEXT NOT NULL,
        revision_mode TEXT DEFAULT 'summary',
        duration_tier TEXT DEFAULT 'medium',
        language TEXT DEFAULT 'en',
        voice_name TEXT DEFAULT '',
        script_text TEXT DEFAULT '',
        content_hash TEXT DEFAULT '',
        audio_path TEXT DEFAULT '',
        audio_mime TEXT DEFAULT 'audio/mpeg',
        file_size INTEGER DEFAULT 0,
        duration_seconds REAL DEFAULT 0.0,
        tts_provider TEXT DEFAULT 'browser-tts',
        ai_mode TEXT DEFAULT 'local-extractive',
        is_saved INTEGER DEFAULT 0,
        last_position_seconds REAL DEFAULT 0.0,
        playback_speed REAL DEFAULT 1.0,
        play_count INTEGER DEFAULT 0,
        last_played_at TIMESTAMP,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE,
        FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE SET NULL,
        FOREIGN KEY (topic_id) REFERENCES topics(id) ON DELETE SET NULL,
        FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE SET NULL,
        FOREIGN KEY (memory_id) REFERENCES memories(id) ON DELETE SET NULL
    );
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS audio_bookmarks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        audio_id INTEGER NOT NULL,
        student_id INTEGER NOT NULL,
        workspace_id INTEGER,
        position_seconds REAL DEFAULT 0.0,
        label TEXT DEFAULT '',
        note TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (audio_id) REFERENCES audio_revisions(id) ON DELETE CASCADE,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE
    );
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS audio_playback_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        audio_id INTEGER NOT NULL,
        student_id INTEGER NOT NULL,
        workspace_id INTEGER,
        position_seconds REAL DEFAULT 0.0,
        playback_speed REAL DEFAULT 1.0,
        completed INTEGER DEFAULT 0,
        played_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (audio_id) REFERENCES audio_revisions(id) ON DELETE CASCADE,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
        FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE
    );
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audio_student_ws ON audio_revisions(student_id, workspace_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audio_content_hash ON audio_revisions(student_id, workspace_id, content_hash)")

    conn.commit()
    conn.close()

def seed_demo_data():
    conn = get_db()
    cursor = conn.cursor()

    # Check if demo student exists
    cursor.execute("SELECT id FROM students WHERE email = 'alex.student@example.com'")
    if cursor.fetchone():
        conn.close()
        return

    print("Seeding initial demo data for AI Digital Memory...")
    
    # 1. Create demo student
    hashed, salt = hash_password("password123")
    cursor.execute("""
    INSERT INTO students (name, email, password_hash, salt, subjects_interest, study_goals, daily_target_minutes, auth_provider, avatar_url)
    VALUES (?, ?, ?, ?, ?, ?, ?, 'local', '')
    """, (
        "Alex Chen",
        "alex.student@example.com",
        hashed,
        salt,
        "Machine Learning, Data Structures, Mathematics",
        "Prepare for Final Exams & Machine Learning Certifications",
        90
    ))
    student_id = cursor.lastrowid
    from backend.workspace import ensure_student_workspace
    demo_ws = ensure_student_workspace(cursor, student_id, name="Alex Chen", email="alex.student@example.com", is_demo=True)
    demo_ws_id = demo_ws["id"]

    # 2. Create Subjects
    subjects_data = [
        ("Machine Learning", "CS401", "#4f46e5", "Supervised, unsupervised algorithms and deep learning concepts"),
        ("Data Structures & Algorithms", "CS201", "#2563eb", "Fundamental structures, trees, graphs, and complexity"),
        ("Linear Algebra", "MATH210", "#7c3aed", "Vectors, matrices, eigenvalues, and coordinate transformations"),
        ("Cellular Biology", "BIO101", "#059669", "Cell structure, metabolic pathways, and cellular respiration")
    ]
    
    subject_map = {}
    for name, code, color, desc in subjects_data:
        cursor.execute("""
        INSERT INTO subjects (student_id, workspace_id, name, code, color, description, attachments)
        VALUES (?, ?, ?, ?, ?, ?, '[]')
        """, (student_id, demo_ws_id, name, code, color, desc))
        subject_map[name] = cursor.lastrowid

    # 3. Create Topics
    topics_data = [
        # ML
        (subject_map["Machine Learning"], "Linear Regression", "Medium", "Cost function J(theta), gradient descent, R-squared and collinearity"),
        (subject_map["Machine Learning"], "Neural Network Backpropagation", "Hard", "Chain rule of calculus, gradient flow, activation derivatives"),
        (subject_map["Machine Learning"], "Support Vector Machines", "Hard", "Max margin hyperplane, kernel trick, slack variables"),
        # DSA
        (subject_map["Data Structures & Algorithms"], "Binary Search Trees", "Easy", "In-order traversal yields sorted order, average O(log n) lookup"),
        (subject_map["Data Structures & Algorithms"], "Dynamic Programming: Knapsack", "Hard", "Overlapping subproblems, 2D memoization table, time complexity"),
        (subject_map["Data Structures & Algorithms"], "Graph Breadth-First Search", "Medium", "Queue-based traversal, shortest path in unweighted graphs"),
        # Math
        (subject_map["Linear Algebra"], "Eigenvalues and Eigenvectors", "Hard", "Characteristic equation det(A - lambda*I) = 0, diagonalizability"),
        (subject_map["Linear Algebra"], "Matrix Multiplication & Inverses", "Easy", "Row by column dot product, determinant checks for singularity"),
        # Bio
        (subject_map["Cellular Biology"], "Cellular Respiration & Krebs Cycle", "Medium", "Glycolysis, acetyl-CoA, citric acid cycle, ATP synthase yield")
    ]

    topic_map = {}
    for sub_id, title, diff, notes in topics_data:
        cursor.execute("""
        INSERT INTO topics (student_id, workspace_id, subject_id, title, difficulty, notes, attachments)
        VALUES (?, ?, ?, ?, ?, ?, '[]')
        """, (student_id, demo_ws_id, sub_id, title, diff, notes))
        topic_map[title] = cursor.lastrowid

    now = datetime.now()

    # 4. Create Historical Study Sessions spanning past 14 days
    sessions_data = [
        # Linear Regression: studied 7 days ago, low quiz score (52%), 4 mistakes -> CLEAR HIGH PRIORITY REVISION
        (topic_map["Linear Regression"], now - timedelta(days=7), 50, "Medium", 52.0, 4, 1, "Struggled with the gradient descent learning rate formula and bias-variance tradeoff.", "needs_revision"),
        
        # Neural Network Backprop: studied 9 days ago, score 48%, 5 mistakes -> CLEAR HIGH PRIORITY REVISION
        (topic_map["Neural Network Backpropagation"], now - timedelta(days=9), 65, "Hard", 48.0, 5, 0, "Confused on computing derivative of sigmoid activation during the backward pass.", "needs_revision"),

        # Dynamic Programming: studied 5 days ago, score 65%, 2 mistakes -> MEDIUM PRIORITY
        (topic_map["Dynamic Programming: Knapsack"], now - timedelta(days=5), 60, "Hard", 65.0, 2, 1, "Understood recursive relation, need more practice drawing the 2D table.", "needs_revision"),

        # Eigenvalues and Eigenvectors: studied 4 days ago, score 72%, 2 mistakes -> MEDIUM PRIORITY
        (topic_map["Eigenvalues and Eigenvectors"], now - timedelta(days=4), 45, "Hard", 72.0, 2, 1, "Calculating roots of 3x3 characteristic polynomial takes too long.", "retained"),

        # Graph BFS: studied 3 days ago, score 84%, 1 mistake -> LOW/MEDIUM PRIORITY
        (topic_map["Graph Breadth-First Search"], now - timedelta(days=3), 40, "Medium", 84.0, 1, 2, "Queue logic is solid. Just need to remember visited set edge cases.", "retained"),

        # Cellular Respiration: studied 2 days ago, score 88%, 1 mistake -> LOW PRIORITY
        (topic_map["Cellular Respiration & Krebs Cycle"], now - timedelta(days=2), 55, "Medium", 88.0, 1, 2, "Memorized electron transport chain complexes and proton pump ATP counts.", "retained"),

        # Binary Search Trees: studied 1 day ago, score 96%, 0 mistakes -> LOW PRIORITY (FRESH)
        (topic_map["Binary Search Trees"], now - timedelta(days=1), 35, "Easy", 96.0, 0, 3, "Very comfortable with recursive insertions and balancing concepts.", "retained"),

        # Matrix Multiplication: studied today, score 100%, 0 mistakes -> LOW PRIORITY (FRESH)
        (topic_map["Matrix Multiplication & Inverses"], now, 30, "Easy", 100.0, 0, 2, "Fast 2x2 inverse formula and row reduction master.", "retained")
    ]

    for top_id, s_date, dur, diff, score, mistakes, rev_cnt, notes, outcome in sessions_data:
        cursor.execute("""
        INSERT INTO study_sessions (student_id, workspace_id, topic_id, study_date, duration_minutes, difficulty, quiz_score, mistakes_count, revisions_count, notes, outcome)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (student_id, demo_ws_id, top_id, s_date.strftime("%Y-%m-%d"), dur, diff, score, mistakes, rev_cnt, notes, outcome))

    # 5. Seed Comprehensive MCQ Quizzes (25 questions per topic, 225 total)
    try:
        from .question_bank import QUESTIONS
    except ImportError:
        try:
            from question_bank import QUESTIONS
        except ImportError:
            import sys
            sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
            from build_question_bank import QUESTIONS

    for topic_title, q_text, opt_a, opt_b, opt_c, opt_d, ans, expl in QUESTIONS:
        top_id = topic_map.get(topic_title)
        if top_id:
            cursor.execute("""
            INSERT INTO quiz_questions (topic_id, question_text, option_a, option_b, option_c, option_d, correct_option, explanation, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'system')
            """, (top_id, q_text, opt_a, opt_b, opt_c, opt_d, ans, expl))

    # 6. Seed Labeled Training Dataset for ML Model (120 realistic benchmark samples)
    # Grounded in cognitive psychology & forgetting curves
    import random
    random.seed(42)

    ml_samples = []
    # Generate balanced labeled outcomes
    for _ in range(120):
        days = round(random.uniform(0.5, 21.0), 1)
        diff_level = random.choice([1, 2, 3]) # 1: Easy, 2: Medium, 3: Hard
        revisions = random.choice([0, 1, 2, 3, 4])
        duration = random.randint(20, 90)
        
        # Realistic quiz score based on revisions and difficulty
        base_score = 60 + (revisions * 8) - (diff_level * 6) + random.uniform(-15, 20)
        quiz_score = max(30.0, min(100.0, round(base_score, 1)))

        mistakes = max(0, int(round((100 - quiz_score) / 15 + random.uniform(-1, 2))))
        
        # Ground truth outcome: 1 = Needs Revision, 0 = Retained
        # Forgetting probability increases with elapsed days, low score, high mistakes, high difficulty; decreases with revisions
        decay_factor = (days * 1.8) + (mistakes * 2.5) + (diff_level * 3.5) - (quiz_score * 0.25) - (revisions * 4.0)
        
        # Add slight stochastic noise
        needs_revision = 1 if decay_factor > 2.0 else 0
        ml_samples.append((days, quiz_score, mistakes, revisions, duration, diff_level, needs_revision, 'benchmark'))

    cursor.executemany("""
    INSERT INTO ml_dataset (days_since_last_study, latest_quiz_score, mistakes_count, revisions_count, study_duration_minutes, difficulty_level, needs_revision, source)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, ml_samples)

    conn.commit()
    conn.close()
    print("Demo data seeded successfully with realistic student history, quizzes, and ML training dataset.")

if __name__ == "__main__":
    init_db()
    seed_demo_data()
