"""Private loopback-only dashboard. Uses the existing verified pipeline, not a second agent."""
from __future__ import annotations
import json
import secrets
import threading
from pathlib import Path
from flask import Flask, abort, flash, redirect, render_template, request, send_file, url_for
from .discovery import ROOT, LOCAL_CONFIG, DEFAULT_CONFIG, DEFAULT_SOURCES, Settings, Job, load_settings, load_sources
from .schemas import MasterResume
from .pipeline_store import rows, manual_submitted, init
from .tracker import list_applications, update_status, STATUSES
from .autopilot import run_cycle
from .email_status import sync, suggestions, confirm

def create_app(root=ROOT, *, runner=run_cycle):
    root=Path(root).resolve()
    app=Flask(__name__,template_folder=str(ROOT/"templates"))
    app.secret_key=secrets.token_hex(32)
    app.config.update(MAX_CONTENT_LENGTH=1_000_000,SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE="Strict")
    token=secrets.token_hex(32)
    master_path=root/"data/master_resume.local.json"
    settings_path=root/"data/private/autopilot.local.json"
    db=root/"output/applications.sqlite3"
    output=root/"output"
    state={"running":False,"message":"Ready. No applications are sent by default.","stats":None}
    lock=threading.Lock()

    @app.before_request
    def security():
        # Prevent DNS rebinding and cross-site writes to a local application.
        if request.host.split(":")[0] not in ("127.0.0.1","localhost"):
            abort(403)
        if request.method=="POST" and not secrets.compare_digest(request.form.get("csrf",""),token):
            abort(403)

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["Content-Security-Policy"]="default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        return response

    def no_running():
        if state["running"]:
            raise ValueError("Wait for the current scan to finish.")

    @app.get("/")
    def index():
        records=rows(db)
        jobs=[]
        for record in records:
            if record["status"]=="filtered":
                continue
            j=Job.model_validate_json(record["job_json"])
            jobs.append(dict(record,job=j))
        term=request.args.get("q","").casefold()
        if term:
            jobs=[x for x in jobs if term in (x["job"].title+" "+x["job"].company+" "+x["job"].location).casefold()]
        applications=list_applications(db)
        master_text=master_path.read_text(encoding="utf-8") if master_path.exists() else json.dumps({"contact":{"name":"","email":""},"skills":[],"education":[],"projects":[],"experience":[]},indent=2)
        settings_text=settings_path.read_text(encoding="utf-8") if settings_path.exists() else DEFAULT_CONFIG.read_text(encoding="utf-8")
        return render_template("dashboard.html",csrf=token,state=dict(state),jobs=jobs[:300],apps=applications,
            mail_events=suggestions(db),ready=master_path.exists(),master_text=master_text,settings_text=settings_text,
            counts={"found":len(records),"review":sum(x["status"] in ("review","prepared") for x in records),"submitted":sum(x["status"]=="submitted" for x in records)},statuses=STATUSES,q=term)

    @app.post("/save/<kind>")
    def save(kind):
        try:
            with lock:
                no_running()
                if kind=="master":
                    if request.form.get("confirm")!="yes":
                        raise ValueError("Confirm that all source facts are accurate.")
                    model=MasterResume.model_validate_json(request.form["payload"])
                    path=master_path
                elif kind=="settings":
                    model=Settings.model_validate_json(request.form["payload"])
                    path=settings_path
                else:
                    abort(404)
                from .onboarding import write_private
                write_private(path,model,replace=path.exists())
            flash("Saved locally.")
        except (ValueError,KeyError,OSError):
            flash("Could not save. Check the JSON format, required fields and confirmation.")
        return redirect(url_for("index"))

    @app.post("/scan")
    def scan():
        with lock:
            if state["running"]:
                flash("A scan is already running.")
                return redirect(url_for("index"))
            try:
                master=MasterResume.model_validate_json(master_path.read_text(encoding="utf-8"))
                settings=load_settings(settings_path) if settings_path.exists() else load_settings(DEFAULT_CONFIG)
                source_path=root/"data/private/job_sources.local.json"
                sources=load_sources(source_path if source_path.exists() else DEFAULT_SOURCES)
            except Exception:
                flash("Save a valid personal master resume and settings first.")
                return redirect(url_for("index"))
            submit=request.form.get("submit")=="yes" and request.form.get("confirm_submit")=="yes"
            state.update(running=True,message="Discovering, screening and verifying resumes…",stats=None)
            def work():
                try:
                    stats=runner(master,settings,sources,db,output/"autopilot",submit=submit)
                    state.update(message="Scan complete. Review the results below.",stats=stats)
                except Exception as exc:
                    state.update(message="Scan failed: "+type(exc).__name__)
                finally:
                    with lock:
                        state["running"]=False
            threading.Thread(target=work,daemon=True).start()
        return redirect(url_for("index"))

    @app.post("/email-sync")
    def mail_sync():
        with lock:
            if state["running"]:
                flash("Wait for the current scan to finish.")
                return redirect(url_for("index"))
            if request.form.get("confirm")!="yes":
                flash("Confirm read-only access to approved sender headers.")
                return redirect(url_for("index"))
            try:
                master=MasterResume.model_validate_json(master_path.read_text(encoding="utf-8"))
                settings=load_settings(settings_path)
                result=sync(db,master,settings)
                flash(f"Email sync complete: {result['review']} new status suggestions.")
            except Exception as exc:
                flash("Email sync unavailable: "+type(exc).__name__+". Verify IMAP settings and sender allowlist.")
        return redirect(url_for("index"))

    @app.post("/email-confirm")
    def mail_confirm():
        with lock:
            if state["running"] or request.form.get("confirm")!="yes":
                flash("Confirm the status and wait for active scans.")
            else:
                flash("Status recorded." if confirm(db,request.form["key"]) else "Status could not be confirmed.")
        return redirect(url_for("index"))

    @app.post("/status")
    def status():
        try:
            with lock:
                no_running()
                if request.form.get("confirm")!="yes":
                    raise ValueError("Confirmation required")
                if request.form.get("job_id"):
                    init(db)
                    ok=manual_submitted(db,request.form["job_id"])
                else:
                    ok=update_status(db,request.form["id"],request.form["status"])
                flash("Status recorded." if ok else "Status could not be updated.")
        except (ValueError,KeyError):
            flash("Confirm the update and stop active scans first.")
        return redirect(url_for("index"))

    @app.get("/resume/<identifier>")
    def resume(identifier):
        row=next((r for r in list_applications(db) if r["id"]==identifier),None)
        if not row:
            abort(404)
        path=Path(row["pdf_path"] or row["markdown_path"]).resolve()
        if not path.is_relative_to(output.resolve()) or not path.is_file():
            abort(404)
        return send_file(path,as_attachment=True,download_name=path.name)
    return app

def serve(port=8765):
    if not 1024<=port<=65535:
        raise ValueError("Port must be 1024–65535")
    from dotenv import load_dotenv
    load_dotenv(ROOT/".env",override=False)
    create_app().run(host="127.0.0.1",port=port,debug=False,use_reloader=False)

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser(description="Private local dashboard")
    p.add_argument("--port",type=int,default=8765)
    serve(p.parse_args().port)
