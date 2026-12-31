"""Bounded cloud operations and optional privacy-preserving notifications."""
import json
import os
import time
import urllib.request
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from pathlib import Path
from . import pipeline_store as store
from .autopilot import run_cycle
from .discovery import Settings, Source, load_sources, fetch_jobs, request_json
from .schemas import MasterResume
from .email_status import sync, suggestions

def now():
    return datetime.now(timezone.utc).isoformat()

def config(db):
    return MasterResume.model_validate(db.get("master")),Settings.model_validate(db.get("settings"))

def fetch_cloud(db,source):
    def get(url):
        if source.provider=="remotive":
            cached=db.get("remotive_cache",{})
            if time.time()-cached.get("attempt",0)<21600:
                if "payload" in cached: return cached["payload"]
                raise RuntimeError("Remotive cooldown")
            db.set("remotive_cache",{"attempt":time.time()})
            payload=request_json(url)
            db.set("remotive_cache",{"attempt":time.time(),"payload":payload})
            return payload
        return request_json(url)
    return fetch_jobs(source,get=get)

def notify(text):
    token=os.environ.get("JOB_TELEGRAM_BOT_TOKEN","")
    chat=os.environ.get("JOB_TELEGRAM_CHAT_ID","")
    if not token or not chat: return False
    import re
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+",token) or not re.fullmatch(r"-?\d+",chat):
        return False
    # No resume, company, job title, or applicant details are sent.
    body=json.dumps({"chat_id":chat,"text":text}).encode()
    try:
        from .discovery import NoRedirect
        req=urllib.request.Request("https://api.telegram.org/bot"+token+"/sendMessage",data=body,
            headers={"Content-Type":"application/json"})
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=10) as response:
            return json.loads(response.read(100_000)).get("ok") is True
    except Exception:
        return False

def recover(db):
    # A terminated invocation may already have sent its last application.
    # Preserve its durable attempt and never repeat the send automatically.
    store.init(db)
    with db.connection() as c:
        c.execute("UPDATE submission_attempts SET outcome='uncertain',detail='Interrupted; confirm employer receipt' WHERE outcome='submitting'")
        c.execute("UPDATE discovered_jobs SET status='uncertain',reason='Interrupted; confirm employer receipt' WHERE status='submitting'")
        # An interrupted preparation has not sent anything. Keep possible orphan data
        # under review rather than generating duplicate resume/application entries.
        c.execute("UPDATE discovered_jobs SET status='failed',reason='Interrupted preparation; review' WHERE status='preparing'")

def run_task(db,kind,manual=False):
    flags=db.get("flags",{})
    if not db.get("master") or not db.get("settings"): return {"status":"setup_required"}
    if not manual and not flags.get(kind,False): return {"status":"paused"}
    master,settings=config(db)
    recover(db)
    result={}
    if kind=="scan":
        sources=[Source.model_validate(x) for x in db.get("sources",[])] or load_sources()
        # Rotate bounded groups; 4 boards per run, including cooldown for public feeds.
        limit=min(4,len(sources))
        cursor=db.get("cursor",0)%len(sources)
        batch=[sources[(cursor+i)%len(sources)] for i in range(limit)]
        # Advance only once a scan completes; idempotent persisted claims survive terminations.
        settings=settings.model_copy(update={"max_preparations_per_run":min(4,settings.max_preparations_per_run)})
        with TemporaryDirectory(prefix="jobagent-") as root:
            result=run_cycle(master,settings,batch,db,Path(root),submit=bool(flags.get("submit",False)),
                             fetch=lambda source:fetch_cloud(db,source),deadline=time.monotonic()+180)
        db.set("cursor",(cursor+limit)%len(sources))
        if flags.get("notifications") and (result.get("uncertain") or result.get("review")):
            result["notified"]=notify(f"Job Agent: {result['prepared']} prepared, {result['review']} awaiting review, {result['uncertain']} uncertain. Open your private dashboard.")
    elif kind=="email":
        if not settings.email_status_senders or not os.environ.get("JOB_IMAP_PASSWORD"):
            return {"status":"email_setup_required"}
        result=sync(db,master,settings,deadline=time.monotonic()+150,max_headers=100)
        if flags.get("notifications") and result["review"]:
            result["notified"]=notify(f"Job Agent: {result['review']} new email status suggestions. Verify them in your private dashboard.")
    elif kind=="digest":
        rows=store.rows(db)
        result={"tracked":len(rows),"review":sum(r["status"] in ("review","prepared") for r in rows),
                "submitted":sum(r["status"]=="submitted" for r in rows),
                "uncertain":sum(r["status"]=="uncertain" for r in rows),
                "email_review":len(suggestions(db))}
        if flags.get("notifications"):
            result["notified"]=notify("Job Agent daily summary: "+", ".join(f"{k}: {v}" for k,v in result.items()))
    else:
        raise ValueError("Unknown task")
    db.set("last_"+kind,{"at":now(),"result":result})
    return result
