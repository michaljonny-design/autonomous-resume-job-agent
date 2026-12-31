"""A lightweight, local SQLite application tracker with parameterized writes."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .schemas import GapAnalysis, JobDescription

STATUSES = ("prepared", "submitted", "interview", "offer", "rejected", "withdrawn")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    company TEXT NOT NULL,
    role TEXT NOT NULL,
    match_score REAL CHECK (match_score IS NULL OR match_score BETWEEN 0 AND 100),
    required_match_score REAL CHECK (required_match_score IS NULL OR required_match_score BETWEEN 0 AND 100),
    profile TEXT NOT NULL DEFAULT 'generic',
    status TEXT NOT NULL CHECK (status IN ('prepared','submitted','interview','offer','rejected','withdrawn')),
    file_path TEXT NOT NULL,
    markdown_path TEXT NOT NULL,
    html_path TEXT NOT NULL,
    pdf_path TEXT,
    audit_path TEXT NOT NULL,
    mode TEXT NOT NULL,
    master_sha256 TEXT NOT NULL,
    hallucinated_skills INTEGER NOT NULL CHECK (hallucinated_skills = 0)
);
"""


@contextmanager
def connection(db: Path) -> Iterator[sqlite3.Connection]:
    if hasattr(db, "connection"):
        with db.connection() as conn:
            conn.execute(_SCHEMA)
            yield conn
        return
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.execute(_SCHEMA)
            if 'profile' not in {row[1] for row in conn.execute('PRAGMA table_info(applications)')}:
                conn.execute("ALTER TABLE applications ADD COLUMN profile TEXT NOT NULL DEFAULT 'generic'")
            yield conn
    finally:
        conn.close()


def log_application(db: Path, application_id: str, jd: JobDescription, gap: GapAnalysis,
                    paths: dict[str, Path], mode: str, master_sha256: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with connection(db) as conn:
        if hasattr(db, "store_artifacts"):
            paths = db.store_artifacts(conn, application_id, paths)
        def path_text(path):
            return str(path) if hasattr(db, "store_artifacts") else str(path.resolve())
        conn.execute(
            """INSERT INTO applications
            (id,created_at,updated_at,company,role,match_score,required_match_score,profile,status,
             file_path,markdown_path,html_path,pdf_path,audit_path,mode,master_sha256,hallucinated_skills)
             VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (application_id, now, now, jd.company, jd.role, gap.match_score, gap.required_match_score, gap.profile,
             "prepared", path_text(paths.get("pdf", paths["markdown"])),
             path_text(paths["markdown"]), path_text(paths["html"]),
             path_text(paths["pdf"]) if "pdf" in paths else None, path_text(paths["audit"]),
             mode, master_sha256, 0),
        )


def list_applications(db: Path) -> list[dict]:
    with connection(db) as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM applications ORDER BY created_at DESC, id DESC")]


def update_status(db: Path, application_id: str, status: str) -> bool:
    if status not in STATUSES:
        raise ValueError("Invalid status.")
    with connection(db) as conn:
        result = conn.execute("UPDATE applications SET status=?, updated_at=? WHERE id=?",
                              (status, datetime.now(timezone.utc).isoformat(), application_id))
        return result.rowcount == 1
