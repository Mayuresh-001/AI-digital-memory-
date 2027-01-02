"""
SQLAlchemy 2.0 ORM Models for AI Digital Memory for Students
============================================================
Fully compatible with both MySQL 8+ (mysql+pymysql://...) and SQLite3.
Preserves all existing tables, relationships, and strict student-level isolation.
"""

from datetime import datetime
from typing import List, Optional

from sqlalchemy import (
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

LargeText = Text().with_variant(LONGTEXT(), "mysql")


class Base(DeclarativeBase):
    pass


class Student(Base):
    __tablename__ = "students"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    salt: Mapped[str] = mapped_column(String(128), nullable=False)
    subjects_interest: Mapped[str] = mapped_column(Text, default="", nullable=False)
    study_goals: Mapped[str] = mapped_column(Text, default="Master core topics and excel in upcoming exams", nullable=False)
    daily_target_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    auth_provider: Mapped[str] = mapped_column(String(32), default="local", nullable=False)
    google_sub: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True)
    avatar_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    sessions: Mapped[List["UserSession"]] = relationship(back_populates="student", cascade="all, delete-orphan")
    subjects: Mapped[List["Subject"]] = relationship(back_populates="student", cascade="all, delete-orphan")
    topics: Mapped[List["Topic"]] = relationship(back_populates="student", cascade="all, delete-orphan")
    study_sessions: Mapped[List["StudySession"]] = relationship(back_populates="student", cascade="all, delete-orphan")
    memories: Mapped[List["Memory"]] = relationship(back_populates="student", cascade="all, delete-orphan")
    documents: Mapped[List["Document"]] = relationship(back_populates="student", cascade="all, delete-orphan")
    workspace: Mapped[Optional["Workspace"]] = relationship(back_populates="owner", cascade="all, delete-orphan", uselist=False)


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (
        Index("idx_workspaces_owner", "owner_student_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_uid: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    owner_student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_demo: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    owner: Mapped["Student"] = relationship(back_populates="workspace")


class UserSession(Base):
    __tablename__ = "sessions"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    token: Mapped[str] = mapped_column(String(255), primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())
    expires_at: Mapped[str] = mapped_column(String(32), nullable=False)

    student: Mapped["Student"] = relationship(back_populates="sessions")


class Subject(Base):
    __tablename__ = "subjects"
    __table_args__ = (
        Index("idx_subjects_student", "student_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    color: Mapped[str] = mapped_column(String(32), default="#2563eb", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    attachments: Mapped[str] = mapped_column(LargeText, default="[]", nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    student: Mapped["Student"] = relationship(back_populates="subjects")
    topics: Mapped[List["Topic"]] = relationship(back_populates="subject", cascade="all, delete-orphan")


class Topic(Base):
    __tablename__ = "topics"
    __table_args__ = (
        Index("idx_topics_student", "student_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    difficulty: Mapped[str] = mapped_column(String(16), default="Medium", nullable=False)
    notes: Mapped[str] = mapped_column(LargeText, default="", nullable=False)
    attachments: Mapped[str] = mapped_column(LargeText, default="[]", nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    student: Mapped["Student"] = relationship(back_populates="topics")
    subject: Mapped["Subject"] = relationship(back_populates="topics")
    study_sessions: Mapped[List["StudySession"]] = relationship(back_populates="topic", cascade="all, delete-orphan")
    quiz_questions: Mapped[List["QuizQuestion"]] = relationship(back_populates="topic", cascade="all, delete-orphan")


class StudySession(Base):
    __tablename__ = "study_sessions"
    __table_args__ = (
        Index("idx_study_sessions_student", "student_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id", ondelete="CASCADE"), nullable=False)
    study_date: Mapped[str] = mapped_column(String(32), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, default=45, nullable=False)
    difficulty: Mapped[str] = mapped_column(String(16), default="Medium", nullable=False)
    quiz_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    mistakes_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    revisions_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    notes: Mapped[str] = mapped_column(LargeText, default="", nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), default="needs_revision", nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    student: Mapped["Student"] = relationship(back_populates="study_sessions")
    topic: Mapped["Topic"] = relationship(back_populates="study_sessions")


class QuizQuestion(Base):
    __tablename__ = "quiz_questions"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    option_a: Mapped[str] = mapped_column(Text, nullable=False)
    option_b: Mapped[str] = mapped_column(Text, nullable=False)
    option_c: Mapped[str] = mapped_column(Text, nullable=False)
    option_d: Mapped[str] = mapped_column(Text, nullable=False)
    correct_option: Mapped[str] = mapped_column(String(1), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="system", nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    topic: Mapped["Topic"] = relationship(back_populates="quiz_questions")


class QuizAttempt(Base):
    __tablename__ = "quiz_attempts"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    total_questions: Mapped[int] = mapped_column(Integer, nullable=False)
    correct_count: Mapped[int] = mapped_column(Integer, nullable=False)
    mistakes_count: Mapped[int] = mapped_column(Integer, nullable=False)
    answers_json: Mapped[str] = mapped_column(LargeText, nullable=False)
    taken_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())


class Revision(Base):
    __tablename__ = "revisions"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True)
    revision_date: Mapped[str] = mapped_column(String(32), nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    retention_score_prior: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), default="revised", nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())


class MLDataset(Base):
    __tablename__ = "ml_dataset"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    days_since_last_study: Mapped[float] = mapped_column(Float, nullable=False)
    latest_quiz_score: Mapped[float] = mapped_column(Float, nullable=False)
    mistakes_count: Mapped[int] = mapped_column(Integer, nullable=False)
    revisions_count: Mapped[int] = mapped_column(Integer, nullable=False)
    study_duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    difficulty_level: Mapped[int] = mapped_column(Integer, nullable=False)
    needs_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="historical", nullable=False)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        Index("idx_documents_student", "student_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    subject_id: Mapped[Optional[int]] = mapped_column(ForeignKey("subjects.id", ondelete="SET NULL"), nullable=True)
    topic_id: Mapped[Optional[int]] = mapped_column(ForeignKey("topics.id", ondelete="SET NULL"), nullable=True)
    semester: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_path: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), default="application/octet-stream", nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    file_ext: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    extracted_text: Mapped[str] = mapped_column(LargeText, default="", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    key_concepts_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    definitions_json: Mapped[str] = mapped_column(LargeText, default="[]", nullable=False)
    formulas_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    uploaded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    student: Mapped["Student"] = relationship(back_populates="documents")
    processing_logs: Mapped[List["DocumentProcessing"]] = relationship(back_populates="document", cascade="all, delete-orphan")
    chunks: Mapped[List["MemoryChunk"]] = relationship(back_populates="document", cascade="all, delete-orphan")


class DocumentProcessing(Base):
    __tablename__ = "document_processing"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    extractor_used: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    memory_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    document: Mapped["Document"] = relationship(back_populates="processing_logs")


class Memory(Base):
    __tablename__ = "memories"
    __table_args__ = (
        Index("idx_memories_student", "student_id"),
        Index("idx_memories_subject", "student_id", "subject_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    subject_id: Mapped[Optional[int]] = mapped_column(ForeignKey("subjects.id", ondelete="SET NULL"), nullable=True)
    topic_id: Mapped[Optional[int]] = mapped_column(ForeignKey("topics.id", ondelete="SET NULL"), nullable=True)
    semester: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(LargeText, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    memory_type: Mapped[str] = mapped_column(String(48), default="Notes", nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    study_date: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    student: Mapped["Student"] = relationship(back_populates="memories")
    tags: Mapped[List["MemoryTag"]] = relationship(back_populates="memory", cascade="all, delete-orphan")
    sources: Mapped[List["MemorySource"]] = relationship(back_populates="memory", cascade="all, delete-orphan")


class MemoryChunk(Base):
    __tablename__ = "memory_chunks"
    __table_args__ = (
        Index("idx_chunks_student", "student_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    memory_id: Mapped[Optional[int]] = mapped_column(ForeignKey("memories.id", ondelete="CASCADE"), nullable=True)
    document_id: Mapped[Optional[int]] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=True)
    chunk_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chunk_label: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    content: Mapped[str] = mapped_column(LargeText, nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    document: Mapped[Optional["Document"]] = relationship(back_populates="chunks")


class MemoryEmbedding(Base):
    __tablename__ = "memory_embeddings"
    __table_args__ = (
        UniqueConstraint("student_id", "target_type", "target_id", name="uq_embedding_target"),
        Index("idx_embeddings_student", "student_id", "target_type"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_id: Mapped[int] = mapped_column(Integer, nullable=False)
    model_name: Mapped[str] = mapped_column(String(64), default="local-tfidf-hash-384-v1", nullable=False)
    dimensions: Mapped[int] = mapped_column(Integer, default=384, nullable=False)
    vector_json: Mapped[str] = mapped_column(LargeText, nullable=False)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class MemoryTag(Base):
    __tablename__ = "memory_tags"
    __table_args__ = (
        UniqueConstraint("memory_id", "tag", name="uq_memory_tag"),
        Index("idx_tags_memory", "memory_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    memory_id: Mapped[int] = mapped_column(ForeignKey("memories.id", ondelete="CASCADE"), nullable=False)
    tag: Mapped[str] = mapped_column(String(64), nullable=False)

    memory: Mapped["Memory"] = relationship(back_populates="tags")


class MemorySource(Base):
    __tablename__ = "memory_sources"
    __table_args__ = (
        Index("idx_sources_memory", "memory_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    memory_id: Mapped[int] = mapped_column(ForeignKey("memories.id", ondelete="CASCADE"), nullable=False)
    document_id: Mapped[Optional[int]] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=True)
    session_id: Mapped[Optional[int]] = mapped_column(ForeignKey("study_sessions.id", ondelete="SET NULL"), nullable=True)
    source_label: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    memory: Mapped["Memory"] = relationship(back_populates="sources")


class AudioRevision(Base):
    __tablename__ = "audio_revisions"
    __table_args__ = (
        Index("idx_audio_student_ws", "student_id", "workspace_id"),
        Index("idx_audio_content_hash", "student_id", "workspace_id", "content_hash"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    subject_id: Mapped[Optional[int]] = mapped_column(ForeignKey("subjects.id", ondelete="SET NULL"), nullable=True)
    topic_id: Mapped[Optional[int]] = mapped_column(ForeignKey("topics.id", ondelete="SET NULL"), nullable=True)
    document_id: Mapped[Optional[int]] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    memory_id: Mapped[Optional[int]] = mapped_column(ForeignKey("memories.id", ondelete="SET NULL"), nullable=True)
    chapter_title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    revision_mode: Mapped[str] = mapped_column(String(32), default="summary", nullable=False)
    duration_tier: Mapped[str] = mapped_column(String(24), default="medium", nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="en", nullable=False)
    voice_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    script_text: Mapped[str] = mapped_column(LargeText, default="", nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    audio_path: Mapped[str] = mapped_column(Text, default="", nullable=False)
    audio_mime: Mapped[str] = mapped_column(String(64), default="audio/mpeg", nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    tts_provider: Mapped[str] = mapped_column(String(48), default="browser-tts", nullable=False)
    ai_mode: Mapped[str] = mapped_column(String(48), default="local-extractive", nullable=False)
    is_saved: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_position_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    playback_speed: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    play_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_played_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    bookmarks: Mapped[List["AudioBookmark"]] = relationship(back_populates="audio", cascade="all, delete-orphan")
    history: Mapped[List["AudioPlaybackHistory"]] = relationship(back_populates="audio", cascade="all, delete-orphan")
    segments: Mapped[List["AudioSegment"]] = relationship(back_populates="audio", cascade="all, delete-orphan")


class AudioSegment(Base):
    __tablename__ = "audio_segments"
    __table_args__ = (
        Index("idx_audio_seg_owner", "audio_id", "student_id", "workspace_id", "segment_index"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    audio_id: Mapped[int] = mapped_column(ForeignKey("audio_revisions.id", ondelete="CASCADE"), nullable=False)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    segment_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    section_title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    script_text: Mapped[str] = mapped_column(LargeText, default="", nullable=False)
    audio_path: Mapped[str] = mapped_column(Text, default="", nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    tts_provider: Mapped[str] = mapped_column(String(48), default="browser-tts", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="completed", nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    last_position_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    audio: Mapped["AudioRevision"] = relationship(back_populates="segments")


class AudioBookmark(Base):
    __tablename__ = "audio_bookmarks"
    __table_args__ = (
        Index("idx_audio_bm_owner", "student_id", "workspace_id", "audio_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    audio_id: Mapped[int] = mapped_column(ForeignKey("audio_revisions.id", ondelete="CASCADE"), nullable=False)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    position_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    label: Mapped[str] = mapped_column(String(180), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    audio: Mapped["AudioRevision"] = relationship(back_populates="bookmarks")


class AudioPlaybackHistory(Base):
    __tablename__ = "audio_playback_history"
    __table_args__ = (
        Index("idx_audio_hist_owner", "student_id", "workspace_id", "played_at"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    audio_id: Mapped[int] = mapped_column(ForeignKey("audio_revisions.id", ondelete="CASCADE"), nullable=False)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    position_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    playback_speed: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    completed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    played_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())

    audio: Mapped["AudioRevision"] = relationship(back_populates="history")
