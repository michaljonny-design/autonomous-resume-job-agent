"""Durable discovered-job state and atomic submission claims."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

from .discovery import Job
from .screening import Screening
from .tracker import connection

SCHEMA = """
CREATE TABLE IF NOT EXISTS discovered_jobs (
    job_key TEXT PRIMARY KEY, canonical_url TEXT NOT NULL UNIQUE,
    company TEXT NOT NULL, title TEXT NOT NULL, location TEXT NOT NULL,
    provider TEXT NOT NULL, job_json TEXT NOT NULL, fingerprint TEXT NOT NULL,
    status TEXT NOT NULL, reason TEXT NOT NULL, profile TEXT,
    score REAL, required_score REAL, auto_eligible INTEGER NOT NULL DEFAULT 0,
    application_id TEXT UNIQUE, pdf_sha256 TEXT, audit_sha256 TEXT,
    first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS submission_attempts (
    job_key TEXT PRIMARY KEY, started_at TEXT NOT NULL, local_day TEXT NOT NULL,
    channel TEXT NOT NULL, outcome TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pipeline_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, job_key TEXT NOT NULL,
    created_at TEXT NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL
);
"""

def now():
    return datetime.now(timezone.utc).isoformat()


def day(tz="UTC"):
    return datetime.now(ZoneInfo(tz)).date().isoformat()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def init(db):
    with connection(db) as conn:
        conn.executescript(SCHEMA)


def event(conn, key, state, detail):
    conn.execute("INSERT INTO pipeline_events(job_key,created_at,state,detail) VALUES(?,?,?,?)", (key,now(),state,detail))


def observe(db, job: Job, fit: Screening):
    """Dedupe by provider key AND normalized application link; never reset submitted/uncertain."""
    ts = now()
    with connection(db) as conn:
        existing = conn.execute("SELECT * FROM discovered_jobs WHERE job_key=? OR canonical_url=?", (job.key, job.canonical_url)).fetchone()
        if existing:
            conn.execute("UPDATE discovered_jobs SET last_seen=? WHERE job_key=?", (ts,existing["job_key"]))
            # Changed JD cannot silently reuse an old prepared resume or an authorization.
            if existing["fingerprint"] != job.fingerprint and existing["status"] in ("prepared","review","filtered","discovered"):
                new_status = "review" if existing["application_id"] else ("discovered" if fit.relevant else "filtered")
                reason = "Posting changed; verify updated description and resume before submission" if existing["application_id"] else fit.reason
                conn.execute("""UPDATE discovered_jobs SET job_json=?,fingerprint=?,status=?,reason=?,profile=?,
                    score=?,required_score=?,auto_eligible=?,updated_at=? WHERE job_key=?""",
                    (job.model_dump_json(),job.fingerprint,new_status,reason,fit.profile,fit.gap.match_score if fit.gap else None,
                     fit.gap.required_match_score if fit.gap else None,int(fit.auto_eligible and not existing["application_id"]),ts,existing["job_key"]))
                event(conn,existing["job_key"],new_status,reason)
            elif existing["status"] in ("discovered","filtered") and not existing["application_id"]:
                new_status = "discovered" if fit.relevant else "filtered"
                conn.execute("""UPDATE discovered_jobs SET status=?,reason=?,profile=?,score=?,required_score=?,auto_eligible=?,updated_at=? WHERE job_key=?""",
                    (new_status,fit.reason,fit.profile,fit.gap.match_score if fit.gap else None,fit.gap.required_match_score if fit.gap else None,int(fit.auto_eligible),ts,existing["job_key"]))
                if new_status != existing["status"]:
                    event(conn,existing["job_key"],new_status,fit.reason)
            return existing["job_key"]
        state = "discovered" if fit.relevant else "filtered"
        conn.execute("""INSERT OR IGNORE INTO discovered_jobs
            (job_key,canonical_url,company,title,location,provider,job_json,fingerprint,status,reason,profile,score,
             required_score,auto_eligible,first_seen,last_seen,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (job.key,job.canonical_url,job.company,job.title,job.location,job.provider,job.model_dump_json(),job.fingerprint,
             state,fit.reason,fit.profile,fit.gap.match_score if fit.gap else None,fit.gap.required_match_score if fit.gap else None,
             int(fit.auto_eligible),ts,ts,ts))
        event(conn,job.key,state,fit.reason)
        return job.key


def claim_prepare(db, key):
    with connection(db) as conn:
        changed = conn.execute("UPDATE discovered_jobs SET status='preparing',updated_at=? WHERE job_key=? AND status='discovered'", (now(),key)).rowcount
        if changed:
            event(conn,key,"preparing","Resume preparation claimed")
        return bool(changed)


def set_state(db, key, state, reason, *, application_id=None, pdf_hash=None, audit_hash=None):
    with connection(db) as conn:
        conn.execute("""UPDATE discovered_jobs SET status=?,reason=?,updated_at=?,
          application_id=COALESCE(?,application_id),pdf_sha256=COALESCE(?,pdf_sha256),audit_sha256=COALESCE(?,audit_sha256) WHERE job_key=?""",
          (state,reason,now(),application_id,pdf_hash,audit_hash,key))
        event(conn,key,state,reason)


def rows(db, *, states=None):
    init(db)
    with connection(db) as conn:
        query = """SELECT j.*,a.status AS application_status,a.pdf_path,a.audit_path,a.master_sha256
                   FROM discovered_jobs j LEFT JOIN applications a ON j.application_id=a.id"""
        args = []
        if states:
            query += " WHERE j.status IN (" + ",".join("?" for _ in states) + ")"
            args = list(states)
        return [dict(row) for row in conn.execute(query + " ORDER BY j.score DESC,j.updated_at DESC",args)]


def claim_submit(db, key, limit, channel, allowed_fingerprint, tz="UTC"):
    with connection(db) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT j.*,a.status AS application_status FROM discovered_jobs j
            JOIN applications a ON j.application_id=a.id WHERE j.job_key=?""",(key,)).fetchone()
        if not row or row["status"] not in ("prepared","review") or not row["auto_eligible"] or row["application_status"] != "prepared" or row["fingerprint"] != allowed_fingerprint:
            return False
        if conn.execute("SELECT 1 FROM submission_attempts WHERE job_key=?", (key,)).fetchone():
            return False
        # A matching manually tracked opening is ambiguous; refuse automatic duplication.
        if conn.execute("SELECT 1 FROM applications WHERE lower(company)=lower(?) AND lower(role)=lower(?) AND id<>? AND status<>'withdrawn'",
                        (row["company"],row["title"],row["application_id"])).fetchone():
            return False
        # Count against the configured calendar day using UTC timestamps; changing
        # timezone does not bypass counting existing attempts within this day.
        local_now=datetime.now(ZoneInfo(tz))
        midnight=local_now.replace(hour=0,minute=0,second=0,microsecond=0).astimezone(timezone.utc).isoformat()
        if conn.execute("SELECT count(*) FROM submission_attempts WHERE started_at>=?", (midnight,)).fetchone()[0] >= limit:
            return False
        conn.execute("INSERT INTO submission_attempts VALUES(?,?,?,?,?,?)",(key,now(),local_now.date().isoformat(),channel,"submitting","Claimed before network send"))
        conn.execute("UPDATE discovered_jobs SET status='submitting',reason=?,updated_at=? WHERE job_key=?",("External submission in progress",now(),key))
        event(conn,key,"submitting",channel)
        return True


def finish_submit(db, key, state, detail):
    if state not in ("submitted","uncertain","failed"):
        raise ValueError("Invalid submission outcome")
    with connection(db) as conn:
        row = conn.execute("SELECT application_id,status FROM discovered_jobs WHERE job_key=?", (key,)).fetchone()
        if not row or row["status"] != "submitting":
            raise RuntimeError("Submission claim no longer active")
        conn.execute("UPDATE submission_attempts SET outcome=?,detail=? WHERE job_key=?",(state,detail,key))
        conn.execute("UPDATE discovered_jobs SET status=?,reason=?,updated_at=? WHERE job_key=?",(state,detail,now(),key))
        if state == "submitted":
            conn.execute("UPDATE applications SET status='submitted',updated_at=? WHERE id=?",(now(),row["application_id"]))
        event(conn,key,state,detail)


def manual_submitted(db,key):
    with connection(db) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT application_id,status FROM discovered_jobs WHERE job_key=?", (key,)).fetchone()
        if not row or not row["application_id"] or row["status"] not in ("review","prepared","uncertain","failed","submitting"):
            return False
        conn.execute("UPDATE discovered_jobs SET status='submitted',reason='User confirmed manual submission',updated_at=? WHERE job_key=?",(now(),key))
        conn.execute("UPDATE applications SET status='submitted',updated_at=? WHERE id=?",(now(),row["application_id"]))
        conn.execute("UPDATE submission_attempts SET outcome='submitted',detail='User confirmed submission' WHERE job_key=?",(key,))
        event(conn,key,"submitted","User confirmed manual submission")
        return True
