"""CLI: apply, list tracked applications, and update a manually submitted status."""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError
from types import SimpleNamespace

from .analyzer import analyze
from .renderer import export_verified
from .schemas import JobDescription, MasterResume
from .profiles import PROFILE_CHOICES, PROFILES, profile_text, resolve_profile
from .tailor import VerificationError, tailor
from .tracker import STATUSES, list_applications, log_application, update_status

ROOT = Path(__file__).resolve().parents[1]
LOCAL_MASTER = ROOT / 'data' / 'master_resume.local.json'


def load_master(path: Path) -> MasterResume:
    if path == LOCAL_MASTER and not path.is_file():
        raise ValueError("Personal master missing. Run 'python -m src.main init' or use 'demo' for fictional data.")
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".yaml", ".yml"}:
        import yaml
        return MasterResume.model_validate(yaml.safe_load(raw))
    if path.suffix.lower() != ".json":
        raise ValueError("Master resume must be JSON or YAML.")
    return MasterResume.model_validate_json(raw)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")[:55] or "application"


def _score(score: float | None) -> str:
    return f"{score:.2f}%" if score is not None else "N/A (no recognized keywords)"


def apply(args: argparse.Namespace) -> int:
    master = load_master(args.master)
    jd = JobDescription(company=args.company, role=args.role, text=args.jd.read_text(encoding='utf-8'), profile=resolve_profile(args.profile, args.role))
    gap = analyze(master, jd)
    resume, verdict, used_mode, warning = tailor(master, jd, gap, args.mode)
    application_id = uuid4().hex
    output = args.output_dir / f"{_slug(jd.company)}-{_slug(jd.role)}-{application_id[:12]}"
    max_projects = args.max_projects if args.max_projects is not None else (3 if args.compact else None)
    max_skills = args.max_skills if args.max_skills is not None else (15 if args.compact else None)
    paths, pdf_warning = export_verified(master, resume, jd, gap, output, used_mode, args.require_pdf,
                                         max_projects=max_projects, max_skills=max_skills)
    if max_projects is not None or max_skills is not None:
        print(f"Compact rendering: {min(len(resume.projects), max_projects or len(resume.projects))} projects, "
              f"{min(len(resume.skills), max_skills or len(resume.skills))} listed skills; full evidence retained in audit.")
    log_application(args.db, application_id, jd, gap, paths, used_mode, master.fingerprint())

    print(f"Role profile: {gap.profile} ({PROFILES[gap.profile].title})")
    print(f"Skill-match score: {_score(gap.match_score)}")
    print(f"Required-skill match: {_score(gap.required_match_score)}")
    print(f"Missing required: {', '.join(gap.missing_required) or 'None'}")
    print(f"Missing preferred: {', '.join(gap.missing_preferred) or 'None'}")
    if gap.unclassified:
        print("Unclassified requirements (review manually): " + " | ".join(gap.unclassified))
    print(f"Verified {verdict.verified_bullets} source-linked bullets; 0 hallucinated skills (all source checks passed).")
    print(f"Tailoring mode: {used_mode}")
    if warning:
        print(f"Note: {warning}", file=sys.stderr)
    if pdf_warning:
        print(f"Note: {pdf_warning}", file=sys.stderr)
    for kind, path in paths.items():
        print(f"{kind.upper()}: {path.resolve()}")
    print(f"Logged in SQLite: {args.db.resolve()} (id: {application_id}; status: prepared)")
    print("No application was submitted.")
    return 0


def _compact_options(parser):
    parser.add_argument("--compact", action="store_true", help="Render up to 3 ranked projects and 15 ranked skills; retain full source audit.")
    parser.add_argument("--max-projects", type=int, help="Explicit rendered project limit (at least 1).")
    parser.add_argument("--max-skills", type=int, help="Explicit listed skill limit (at least 5).")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Evidence-constrained resume tailoring and local job tracker.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init", help="Create your own private master and search preferences via guided prompts.")
    p.add_argument("--import-master", type=Path, help="Import an already verified structured JSON/YAML master instead of entering facts.")
    p = sub.add_parser("configure", help="Change private search preferences; preserves existing authorizations.")
    p = sub.add_parser("validate", help="Validate master resume and search settings locally without network access.")
    p.add_argument("--master", type=Path, default=LOCAL_MASTER)
    p.add_argument("--config", type=Path)
    p = sub.add_parser("email-sync",help="Read approved sender headers and queue suggested application statuses.")
    p.add_argument("--db",type=Path,default=ROOT/"output/applications.sqlite3")
    p.add_argument("--master",type=Path,default=LOCAL_MASTER)
    p.add_argument("--config",type=Path)
    p = sub.add_parser("dashboard", help="Launch the private local web dashboard.")
    p.add_argument("--port",type=int,default=8765)
    p = sub.add_parser("demo", help="Run a fictional offline demonstration in a new isolated output folder.")
    p = sub.add_parser("apply", help="Prepare a tailored resume and track the application locally.")
    p.add_argument("--jd", required=True, type=Path)
    p.add_argument("--company", required=True)
    p.add_argument("--role", required=True)
    p.add_argument("--master", type=Path, default=LOCAL_MASTER)
    p.add_argument("--profile", choices=PROFILE_CHOICES, default="auto")
    p.add_argument("--output-dir", type=Path, default=ROOT / "output")
    p.add_argument("--db", type=Path, default=ROOT / "output" / "applications.sqlite3")
    p.add_argument("--mode", choices=["offline", "llm"], default="offline")
    p.add_argument("--require-pdf", action="store_true", help="Fail instead of logging an application without its PDF.")
    _compact_options(p)
    p = sub.add_parser("batch", help="Prepare multiple applications from a local JSON manifest (no submission).")
    p.add_argument("--jobs", type=Path, required=True)
    p.add_argument("--master", type=Path, default=LOCAL_MASTER)
    p.add_argument("--output-dir", type=Path, default=ROOT / "output")
    p.add_argument("--db", type=Path, default=ROOT / "output" / "applications.sqlite3")
    p.add_argument("--mode", choices=["offline", "llm"], default="offline")
    p.add_argument("--require-pdf", action="store_true")
    _compact_options(p)
    p = sub.add_parser("assess", help="Compare source evidence against role profiles or a specific JD, without writing an application.")
    p.add_argument("--master", type=Path, default=LOCAL_MASTER)
    p.add_argument("--profile", choices=PROFILE_CHOICES, default="auto")
    p.add_argument("--jd", type=Path)
    p.add_argument("--role", default="General role")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("profiles", help="List the supported role profiles.")
    p = sub.add_parser("list", help="List tracked applications.")
    p.add_argument("--db", type=Path, default=ROOT / "output" / "applications.sqlite3")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("status", help="Manually change the status of a tracked application.")
    p.add_argument("--id", required=True)
    p.add_argument("--status", required=True, choices=STATUSES)
    p.add_argument("--db", type=Path, default=ROOT / "output" / "applications.sqlite3")
    from .discovery import DEFAULT_SOURCES
    p = sub.add_parser("autopilot", help="Discover jobs, screen, tailor and track; optionally submit via authorized channels.")
    p.add_argument("--master", type=Path, default=LOCAL_MASTER)
    p.add_argument("--config", type=Path, help="Private settings JSON; falls back to the example.")
    p.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    p.add_argument("--db", type=Path, default=ROOT / "output" / "applications.sqlite3")
    p.add_argument("--output-dir", type=Path, default=ROOT / "output" / "autopilot")
    p.add_argument("--mode", choices=["offline", "llm"], default="offline")
    p.add_argument("--submit", action="store_true", help="Opt in to sending via individually authorized channels. Never bypass hosted forms.")
    p.add_argument("--watch", action="store_true", help="Repeat until stopped; the host must remain awake.")
    p.add_argument("--interval-minutes", type=int)
    p = sub.add_parser("queue", help="Show discovered jobs, manual application links and verified resumes.")
    p.add_argument("--db", type=Path, default=ROOT / "output" / "applications.sqlite3")
    p.add_argument("--all", action="store_true", help="Include filtered and submitted jobs.")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("mark-submitted", help="Record an externally confirmed/manual application.")
    p.add_argument("--job-id", required=True)
    p.add_argument("--db", type=Path, default=ROOT / "output" / "applications.sqlite3")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env", override=False)
        args = build_parser().parse_args(argv)
        if args.command == "email-sync":
            from .email_status import sync
            from .discovery import load_settings
            print(json.dumps(sync(args.db,load_master(args.master),load_settings(args.config)),indent=2))
            print("Review email status suggestions in the dashboard.")
            return 0
        if args.command == "dashboard":
            from .dashboard import serve
            serve(args.port)
            return 0
        if args.command == "init":
            from .onboarding import initialize
            from .discovery import LOCAL_CONFIG
            return initialize(LOCAL_MASTER,LOCAL_CONFIG,args.import_master)
        if args.command == "configure":
            from .onboarding import configure
            from .discovery import LOCAL_CONFIG
            return configure(LOCAL_CONFIG)
        if args.command == "validate":
            from .discovery import load_settings
            master=load_master(args.master)
            settings=load_settings(args.config)
            print(f"Validated {len(master.skills)} source skills, {len(master.projects)} projects, {len(master.experience)} experience entries.")
            print("Search settings valid. No applications sent.")
            return 0
        if args.command == "demo":
            dest=ROOT / "output" / "demo" / uuid4().hex[:12]
            print("FICTIONAL OFFLINE DEMO — no real applications or network calls.")
            demo=SimpleNamespace(master=ROOT / "data" / "master_resume.json",jd=ROOT / "data" / "sample_jd.txt",
                company="Acme Corp (fictional)",role="Python Intern",profile="python",output_dir=dest,db=dest/"demo.sqlite3",
                mode="offline",require_pdf=False,compact=True,max_projects=None,max_skills=None)
            return apply(demo)
        if args.command == "autopilot":
            from .autopilot import run
            return run(args, load_master(args.master))
        if args.command == "queue":
            from .autopilot import queue
            return queue(args)
        if args.command == "mark-submitted":
            from .pipeline_store import init, manual_submitted
            init(args.db)
            if manual_submitted(args.db,args.job_id):
                print("Recorded user-confirmed submission.")
                return 0
            print("Job ID not found or not prepared for manual confirmation.",file=sys.stderr)
            return 1
        if args.command == "apply":
            return apply(args)
        if args.command == "batch":
            jobs = json.loads(args.jobs.read_text(encoding="utf-8"))
            if not isinstance(jobs, list) or not jobs:
                raise ValueError("Jobs manifest must be a non-empty JSON array.")
            prepared = []
            seen = set()
            for index, job in enumerate(jobs):
                if not isinstance(job, dict) or set(job) - {"company", "role", "jd", "profile"} or not {"company", "role", "jd"} <= set(job):
                    raise ValueError(f"Invalid manifest entry {index + 1}.")
                if any(not isinstance(v, str) or not v.strip() for v in job.values()):
                    raise ValueError(f"Manifest entry {index + 1} contains invalid text.")
                jd_path = (args.jobs.parent / job["jd"]).resolve()
                profile = resolve_profile(job.get("profile", "auto"), job["role"])
                # Validate all jobs before writing any output; duplicate entries run once.
                jd = JobDescription(company=job["company"], role=job["role"], text=jd_path.read_text(encoding="utf-8"), profile=profile)
                key = (jd.company.casefold(), jd.role.casefold(), jd.text, profile)
                if key not in seen:
                    seen.add(key)
                    prepared.append(SimpleNamespace(company=jd.company, role=jd.role, jd=jd_path, profile=profile,
                        master=args.master, output_dir=args.output_dir, db=args.db, mode=args.mode, require_pdf=args.require_pdf,
                        compact=args.compact, max_projects=args.max_projects, max_skills=args.max_skills))
            for job_args in prepared:
                print(f"\nPreparing {job_args.company} — {job_args.role}")
                apply(job_args)
            print(f"Prepared {len(prepared)} unique applications; review before submitting.")
            return 0
        if args.command == "profiles":
            for key, spec in PROFILES.items():
                print(f"{key}: {spec.title}")
            return 0
        if args.command == "assess":
            master = load_master(args.master)
            if args.jd:
                profile = resolve_profile(args.profile, args.role)
                jd = JobDescription(company="Assessment only", role=args.role, text=args.jd.read_text(encoding="utf-8"), profile=profile)
                results = [(profile, analyze(master, jd))]
            else:
                selected = [k for k in PROFILES if k != "generic"] if args.profile == "auto" else [args.profile]
                results = [(k, analyze(master, JobDescription(company="Illustrative baseline", role=PROFILES[k].title,
                                  text=profile_text(k), profile=k))) for k in selected]
            if args.json:
                print(json.dumps([{"profile": k, "title": PROFILES[k].title, "source": "provided JD" if args.jd else "illustrative role baseline", **g.model_dump()} for k, g in results], indent=2))
            else:
                print("Source: " + ("provided job description" if args.jd else "illustrative role baseline (not a real job posting)"))
                for k, g in results:
                    print(f"{PROFILES[k].title}: {_score(g.match_score)} overall | required {_score(g.required_match_score)}")
                    print(f"  Missing required: {', '.join(g.missing_required) or 'None'}")
                    print(f"  Missing preferred: {', '.join(g.missing_preferred) or 'None'}")
            return 0
        if args.command == "list":
            rows = list_applications(args.db)
            if args.json:
                print(json.dumps(rows, indent=2))
            elif not rows:
                print("No applications tracked yet.")
            else:
                for row in rows:
                    print(f"{row['id']} | {row['company']} | {row['role']} | {_score(row['match_score'])} | {row['status']}")
            return 0
        if update_status(args.db, args.id, args.status):
            print(f"Updated {args.id} to {args.status}.")
            return 0
        print("Application ID not found.", file=sys.stderr)
        return 1
    except EOFError:
        print("Input ended. Run the guided setup in an interactive terminal.",file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Agent stopped. In-flight submissions require receipt verification.",file=sys.stderr)
        return 130
    except (OSError, ValueError, ValidationError, VerificationError, RuntimeError, sqlite3.Error, ImportError) as exc:
        # Pydantic's default includes source values. Suppress those for privacy.
        if isinstance(exc, ValidationError):
            print("Error: validation failed at " + ", ".join(".".join(map(str, e["loc"])) for e in exc.errors()), file=sys.stderr)
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
