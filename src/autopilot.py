"""Local discovery → screening → verified tailoring → authorized submission → tracking."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from uuid import uuid4

from . import pipeline_store as store
from .discovery import Job, load_settings, load_sources, fetch_jobs, DEFAULT_SOURCES
from .screening import screen, ENTRY, Screening
from .schemas import JobDescription, TailoredResume
from .tailor import tailor, assert_verified
from .renderer import export_verified, compact_projection
from .tracker import log_application
from .submission import prepare_submission, ReviewRequired


def verify_prepared_record(master, record):
    """Verify full evidence, then verify that the compact artifact is its exact projection."""
    full = TailoredResume.model_validate(record["tailored_resume"])
    rendered = TailoredResume.model_validate(record["rendered_resume"])
    assert_verified(master,full)
    if record.get("master_sha256") != master.fingerprint() or rendered != compact_projection(full,3,15):
        raise ReviewRequired("Compact resume is not the verified source projection")
    return True


def run_cycle(master, settings, sources, db, output_dir, mode="offline", submit=False,
              *, fetch=fetch_jobs, prepare_channel=prepare_submission, deadline=None):
    store.init(db)
    stats = dict(boards=len(sources),failed_boards=0,malformed=0,found=0,relevant=0,prepared=0,
                 submitted=0,review=0,uncertain=0,failed=0,filtered=0)
    # Only openings fetched successfully during this cycle can be submitted.
    current = {}
    for source in sources:
        if deadline is not None and time.monotonic() > deadline:
            break
        try:
            jobs, malformed = fetch(source)
            stats["malformed"] += malformed
        except Exception as exc:
            stats["failed_boards"] += 1
            print(f"Board unavailable: {source.company} ({type(exc).__name__})",file=sys.stderr)
            continue
        for job in jobs:
            stats["found"] += 1
            try:
                fit = screen(job,master,settings)
            except (ValueError,TypeError):
                fit = Screening("generic",False,False,"Malformed/unclassifiable listing")
            if fit.relevant:
                stats["relevant"] += 1
            else:
                stats["filtered"] += 1
            key = store.observe(db,job,fit)
            current[key]=(job,fit)
    # Rank by coverage; limit preparation work per run without discarding the remainder.
    pending = store.rows(db,states=("discovered",))
    pending.sort(key=lambda r: (bool(ENTRY.search(r["title"])) if settings.target_level=="entry-level" else True,bool(r["auto_eligible"]),r["score"] if r["score"] is not None else -1),reverse=True)
    for row in pending:
        if (deadline is not None and time.monotonic() > deadline) or stats["prepared"] >= settings.max_preparations_per_run:
            break
        if row["job_key"] not in current:
            continue
        job,fit = current[row["job_key"]]
        if not fit.relevant or not fit.gap or not store.claim_prepare(db,row["job_key"]):
            continue
        key = row["job_key"]
        try:
            jd = JobDescription(company=job.company,role=job.title,profile=fit.profile,text=job.description)
            resume, verdict, used, warning = tailor(master,jd,fit.gap,mode)
            application_id = uuid4().hex
            paths,pdf_warning = export_verified(master,resume,jd,fit.gap,output_dir / application_id,used,max_projects=3,max_skills=15)
            log_application(db,application_id,jd,fit.gap,paths,used,master.fingerprint())
            state = "prepared" if fit.auto_eligible and "pdf" in paths else "review"
            reason = fit.reason if state == "review" else "Verified resume prepared; pending channel authorization"
            if pdf_warning:
                reason += "; PDF unavailable"
            store.set_state(db,key,state,reason,application_id=application_id,
                            pdf_hash=store.sha(paths["pdf"]) if "pdf" in paths else None,audit_hash=store.sha(paths["audit"]))
            stats["prepared"] += 1
        except Exception as exc:
            # No automatic retry after partially completed preparation.
            store.set_state(db,key,"failed","Preparation failed: "+type(exc).__name__)
            stats["failed"] += 1
    for row in store.rows(db,states=("prepared","review")):
        if deadline is not None and time.monotonic() > deadline:
            break
        key = row["job_key"]
        if key not in current or not row["application_id"] or row["application_status"] != "prepared":
            continue
        job,fit = current[key]
        if not fit.auto_eligible or not row["auto_eligible"]:
            continue
        if not submit:
            if row["status"] == "prepared":
                store.set_state(db,key,"review","Submission disabled; verified resume ready for manual application")
            continue
        # Fail closed on changed master, artifact tampering or unavailable PDF.
        try:
            if row["fingerprint"] != job.fingerprint or row["master_sha256"] != master.fingerprint():
                raise ReviewRequired("Posting or master changed; regenerate/verify manually")
            if hasattr(db, "hydrate"):
                pdf,audit = db.hydrate(row["pdf_path"],output_dir),db.hydrate(row["audit_path"],output_dir)
            else:
                pdf,audit = Path(row["pdf_path"]),Path(row["audit_path"])
            if store.sha(pdf) != row["pdf_sha256"] or store.sha(audit) != row["audit_sha256"]:
                raise ReviewRequired("Prepared artifact checksum mismatch")
            record = json.loads(audit.read_text(encoding="utf-8"))
            verify_prepared_record(master,record)
            channel = prepare_channel(job,master,settings,pdf)
        except ReviewRequired as exc:
            store.set_state(db,key,"review",str(exc))
            continue
        except Exception as exc:
            store.set_state(db,key,"review","Preflight failed: "+type(exc).__name__)
            continue
        if not store.claim_submit(db,key,settings.daily_submission_limit,channel.channel,job.fingerprint,settings.timezone):
            # No send if cap reached, existing manual app, another process or prior attempt.
            continue
        try:
            detail = channel.send()
            if not isinstance(detail,str) or not detail:
                raise RuntimeError("No submission acknowledgment")
            store.finish_submit(db,key,"submitted",detail)
            stats["submitted"] += 1
        except Exception as exc:
            # A timeout, failed response or interrupted network request may already have sent.
            # Never assume it failed; never automatically retry.
            store.finish_submit(db,key,"uncertain","Check employer/SMTP receipt before retry: "+type(exc).__name__)
            stats["uncertain"] += 1
    stats["review"] = len(store.rows(db,states=("review","prepared")))
    return stats


def run(args, master):
    settings=load_settings(args.config)
    sources=load_sources(args.sources)
    interval=args.interval_minutes or settings.interval_minutes
    if interval < 15 or interval > 1440:
        raise ValueError("Polling interval must be 15–1440 minutes")
    while True:
        print("Autopilot: "+("authorized submission enabled" if args.submit else "prepare-only mode"),flush=True)
        stats=run_cycle(master,settings,sources,args.db,args.output_dir,args.mode,args.submit)
        print(json.dumps(stats,indent=2),flush=True)
        if stats["failed_boards"] == stats["boards"]:
            print("All boards failed; no live discovery verified. Check internet/source access.",file=sys.stderr)
        if not args.watch:
            return 1 if stats["failed_boards"] == stats["boards"] else 0
        print(f"Next discovery cycle in {interval} minutes. Ctrl-C stops the agent.",flush=True)
        try:
            time.sleep(interval*60)
            # Reload the master and config each cycle. Stop if the user deleted them.
            from .main import load_master
            master=load_master(args.master)
            settings=load_settings(args.config)
            sources=load_sources(args.sources)
        except KeyboardInterrupt:
            return 0


def queue(args):
    states = None if args.all else ("discovered","preparing","prepared","review","submitting","uncertain","failed")
    rows=store.rows(args.db,states=states)
    result=[]
    for row in rows:
        job=Job.model_validate_json(row["job_json"])
        result.append(dict(job_id=row["job_key"],company=job.company,role=job.title,location=job.location,profile=row["profile"],
                           source=job.provider,job_fingerprint=job.fingerprint,status=row["status"],application_status=row["application_status"],reason=row["reason"],score=row["score"],
                           required_score=row["required_score"],application_id=row["application_id"],apply_url=job.apply_url,
                           pdf_path=row["pdf_path"],audit_path=row["audit_path"],last_seen=row["last_seen"]))
    if args.json:
        print(json.dumps(result,indent=2))
    else:
        if not result: print("No jobs in queue.")
        for r in result:
            print(f'{r["job_id"]} | {r["company"]} — {r["role"]} | {r["location"]} | {r["status"]} | match={r["score"]}')
            print(f'  {r["reason"]}\n  Source: {r["source"]} | Apply: {r["apply_url"]}\n  PDF: {r["pdf_path"] or "not prepared"}')
    return 0
