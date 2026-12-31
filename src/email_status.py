"""Opt-in read-only IMAP status detection; no body access, replies or mailbox changes."""
from __future__ import annotations
import hashlib
import imaplib
import os
import re
import ssl
import time
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from .tracker import connection
from .discovery import EMAIL

PATTERNS={
    "interview":r"\b(?:interview invitation|interview request|invite to interview|interview scheduled|invitation to interview)\b",
    "rejected":r"\b(?:application unsuccessful|application declined|application not selected|application rejected|not moving forward)\b",
    "offer":r"\b(?:job offer|offer letter|employment offer)\b",
}

def classify(subject):
    # Avoid cancellation, uncertainty, phishing wording, and mixed signals.
    if re.search(r"\b(?:cancelled|canceled|rescheduled|withdrawn|not an offer|fake|sample|test|practice|reminder|update)\b",subject,re.I):
        return None
    matches=[status for status,pattern in PATTERNS.items() if re.search(pattern,subject,re.I)]
    return matches[0] if len(matches)==1 else None

def process_header(db,settings,raw):
    msg=BytesParser(policy=policy.default).parsebytes(raw)
    sender=parseaddr(str(msg.get("From","")))[1].casefold()
    mid=str(msg.get("Message-ID","")).strip()
    subject=str(msg.get("Subject",""))
    status=classify(subject)
    if not mid or not status or not EMAIL.fullmatch(sender):
        return "ignored"
    # Exact allowed sender is not proof of authentication; treat every signal as
    # reviewable evidence, not proof of a hiring decision.
    companies={x.company.casefold() for x in settings.email_status_senders if x.address.casefold()==sender}
    if not companies:
        return "ignored"
    try:
        sent=parsedate_to_datetime(str(msg.get("Date","")))
        if sent.tzinfo is None or sent>datetime.now(timezone.utc)+timedelta(hours=1):
            return "ignored"
    except (ValueError,TypeError):
        return "ignored"
    with connection(db) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS email_status_events(
          message_key TEXT PRIMARY KEY, application_id TEXT NOT NULL, suggested_status TEXT NOT NULL,
          received_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'review')""")
        key=hashlib.sha256((sender+"\0"+mid).encode()).hexdigest()
        if conn.execute("SELECT 1 FROM email_status_events WHERE message_key=?",(key,)).fetchone():
            return "duplicate"
        matches=[a for a in conn.execute("SELECT id,company,role,status,created_at FROM applications WHERE status IN ('submitted','interview','offer')")
                 if a["company"].casefold() in companies and re.search(r"(?<!\w)"+re.escape(a["role"])+r"(?!\w)",subject,re.I)
                 and sent >= datetime.fromisoformat(a["created_at"])]
        if len(matches)!=1:
            return "ignored"
        # Only propose status changes; the user verifies sender authenticity and
        # accepts the suggestion. No inferred hiring outcomes from subject alone.
        conn.execute("INSERT INTO email_status_events(message_key,application_id,suggested_status,received_at) VALUES(?,?,?,?)",
                     (key,matches[0]["id"],status,sent.isoformat()))
        return "review"

def suggestions(db):
    with connection(db) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS email_status_events(
          message_key TEXT PRIMARY KEY, application_id TEXT NOT NULL, suggested_status TEXT NOT NULL,
          received_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'review')""")
        return [dict(x) for x in conn.execute("""SELECT e.*,a.company,a.role FROM email_status_events e JOIN applications a ON a.id=e.application_id WHERE e.status='review' ORDER BY e.received_at DESC""")]

def confirm(db,key):
    with connection(db) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row=conn.execute("""SELECT e.*,a.status AS current_status FROM email_status_events e JOIN applications a ON a.id=e.application_id WHERE message_key=? AND e.status='review'""",(key,)).fetchone()
        if not row or row["current_status"] not in ("submitted","interview","offer") or row["suggested_status"]=="interview" and row["current_status"]=="offer":
            return False
        conn.execute("UPDATE applications SET status=?,updated_at=? WHERE id=?",
                     (row["suggested_status"],datetime.now(timezone.utc).isoformat(),row["application_id"]))
        conn.execute("UPDATE email_status_events SET status='confirmed' WHERE message_key=?",(key,))
        return True

def sync(db,master,settings,client_factory=imaplib.IMAP4_SSL, *, deadline=None, max_headers=100):
    if not settings.email_status_senders:
        raise ValueError("Configure exact approved email_status_senders first")
    host,user,password=(os.environ.get(k,"") for k in ("JOB_IMAP_HOST","JOB_IMAP_USER","JOB_IMAP_PASSWORD"))
    if not re.fullmatch(r"[A-Za-z0-9.-]+",host) or user.casefold()!=master.contact.email.casefold() or not password:
        raise ValueError("Configure authorized IMAP host, master email and app password in .env")
    counts={"review":0,"duplicate":0,"ignored":0}
    with client_factory(host,993,ssl_context=ssl.create_default_context(),timeout=20) as client:
        client.login(user,password)
        if client.select("INBOX",readonly=True)[0]!="OK":
            raise RuntimeError("Could not read inbox")
        since=(datetime.now(timezone.utc)-timedelta(days=30)).strftime("%d-%b-%Y")
        seen=set()
        for sender in sorted({a.address for a in settings.email_status_senders}):
            if deadline is not None and time.monotonic()>deadline:
                break
            # Exact validated email addresses, recent messages only, header-only fetch.
            result,ids=client.uid("SEARCH",None,"SINCE",since,"FROM",'"'+sender+'"')
            if result!="OK":
                continue
            for uid in ids[0].split()[-max_headers:]:
                if deadline is not None and time.monotonic()>deadline:
                    break
                if uid in seen:
                    continue
                seen.add(uid)
                result,parts=client.uid("FETCH",uid,"(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID DATE)])")
                if result!="OK":
                    continue
                for part in parts:
                    if isinstance(part,tuple) and isinstance(part[1],bytes):
                        counts[process_header(db,settings,part[1])]+=1
    return counts
