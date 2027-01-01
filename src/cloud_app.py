"""Single-owner, authenticated cloud dashboard. No personal data in the deployment."""
import hmac
import hashlib
import os
import secrets
import json
from datetime import timedelta
from io import BytesIO
from functools import wraps
from flask import Flask, abort, flash, redirect, render_template, request, session, send_file, jsonify, url_for
from .cloud_db import CloudDB, Busy
from .cloud_jobs import run_task
from .discovery import ROOT, Settings, Job, load_settings, DEFAULT_CONFIG
from .schemas import MasterResume
from .resume_import import extract_text, candidate_fields, wizard_master
from .tracker import list_applications, update_status, STATUSES
from .pipeline_store import rows, manual_submitted
from .email_status import suggestions, confirm

def create_cloud_app(db_factory=None):
    app=Flask(__name__,template_folder=str(ROOT/"templates"))
    app.secret_key=os.getenv("CLOUD_SECRET") or secrets.token_hex(48)
    app.config.update(MAX_CONTENT_LENGTH=2_100_000,SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SECURE=True,SESSION_COOKIE_SAMESITE="Strict",
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=8))
    def configured():
        return bool(os.getenv("DATABASE_URL") and len(os.getenv("CLOUD_PASSWORD",""))>=24
                    and len(os.getenv("CLOUD_SECRET",""))>=32 and len(os.getenv("CRON_SECRET",""))>=32)
    def csrf():
        if "csrf" not in session: session["csrf"]=secrets.token_urlsafe(32)
        return session["csrf"]
    def password_marker():
        return hmac.new(app.secret_key.encode(),os.environ.get("CLOUD_PASSWORD","").encode(),hashlib.sha256).hexdigest()
    def auth(fn):
        @wraps(fn)
        def wrapped(*args,**kwargs):
            if not configured(): return render_template("cloud_login.html",configured=False),503
            if not hmac.compare_digest(session.get("authenticated",""),password_marker()): return redirect(url_for("login"))
            if request.method=="POST" and not hmac.compare_digest(request.form.get("csrf",""),csrf()): abort(403)
            return fn(*args,**kwargs)
        return wrapped
    def readiness(settings):
        settings = settings or {}
        def present(*names):
            return all(bool(os.getenv(name, "").strip()) for name in names)
        api_channels = any(
            os.getenv(item.get("api_key_env", ""), "")
            for provider in ("greenhouse", "lever", "ashby")
            for item in settings.get(provider + "_authorizations", [])
        )
        smtp = present("JOB_SMTP_HOST", "JOB_SMTP_USER", "JOB_SMTP_PASSWORD")
        return {
            "email": bool(settings.get("email_status_senders")) and present("JOB_IMAP_HOST", "JOB_IMAP_USER", "JOB_IMAP_PASSWORD"),
            "submit": bool(api_channels or (settings.get("email_authorizations") and smtp)),
            "notifications": present("JOB_TELEGRAM_BOT_TOKEN", "JOB_TELEGRAM_CHAT_ID"),
        }
    def database():
        return db_factory() if db_factory else CloudDB.open(os.environ["DATABASE_URL"])
    @app.after_request
    def security(response):
        response.headers.update({"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY",
            "Referrer-Policy":"no-referrer","Content-Security-Policy":"default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'","Strict-Transport-Security":"max-age=31536000"})
        return response
    @app.errorhandler(Busy)
    def busy(_): return "Another task is running. Please retry shortly.",409
    @app.errorhandler(500)
    def error(_): return "Cloud operation failed; check private deployment logs.",500
    @app.get("/health")
    def health(): return jsonify({"version":"2.0.0","configured":configured()})
    @app.route("/login",methods=["GET","POST"])
    def login():
        if not configured(): return render_template("cloud_login.html",configured=False),503
        if request.method=="POST":
            if not hmac.compare_digest(request.form.get("csrf",""),csrf()): abort(403)
            if hmac.compare_digest(request.form.get("password","").encode(),os.environ["CLOUD_PASSWORD"].encode()):
                session.clear(); session["authenticated"]=password_marker(); session.permanent=True
                return redirect(url_for("index"))
            flash("Incorrect password.")
        return render_template("cloud_login.html",configured=True,csrf=csrf())
    @app.post("/logout")
    @auth
    def logout():
        session.clear()
        return redirect(url_for("login"))
    @app.get("/")
    @auth
    def index():
        with database() as db:
            records=rows(db)
            jobs=[dict(r,job=Job.model_validate_json(r["job_json"])) for r in records if r["status"]!="filtered"]
            flags=db.get("flags",{})
            master=db.get("master")
            settings=db.get("settings",load_settings(DEFAULT_CONFIG).model_dump(mode="json"))
            return render_template("cloud_dashboard.html",csrf=csrf(),master=master,
                readiness=readiness(settings),
                scheduled={k:db.get("scheduled_"+k) for k in ("scan","email","digest")},
                master_json=json.dumps(master or {},indent=2),settings_json=json.dumps(settings,indent=2),
                settings=settings,jobs=jobs[:250],apps=list_applications(db),mail_events=suggestions(db),
                flags=flags,statuses=STATUSES,last={k:db.get("last_"+k) for k in ("scan","email","digest")},
                counts={"found":len(records),"review":sum(r["status"] in ("review","prepared") for r in records),
                        "submitted":sum(r["status"]=="submitted" for r in records)})
    @app.route("/import",methods=["GET","POST"])
    @auth
    def import_resume():
        if request.method=="GET":
            return render_template("cloud_import.html",text="",draft={"name":"","email":"","skills":""},csrf=csrf())
        try:
            f=request.files["document"]
            extracted=extract_text(f.filename,f.read(2_000_001))
            return render_template("cloud_import.html",text=extracted,draft=candidate_fields(extracted),csrf=csrf())
        except Exception:
            flash("Could not extract text. Use a readable PDF/DOCX up to 2 MB (not scanned).")
            return redirect(url_for("index"))
    @app.post("/master")
    @auth
    def master_save():
        try:
            if request.form.get("confirm")!="yes": raise ValueError()
            master=MasterResume.model_validate_json(request.form["payload"]) if "payload" in request.form else wizard_master(request.form)
            with database() as db:
                db.set("master",master.model_dump(mode="json"))
                db.set("flags",{**db.get("flags",{}),"submit":False,"email":False})
            flash("Verified source saved. Re-enable email and submission only after reviewing settings.")
        except (ValueError,KeyError): flash("Check all source fields and confirm accuracy.")
        return redirect(url_for("index"))
    @app.post("/settings")
    @auth
    def settings_save():
        try:
            with database() as db:
                if "payload" in request.form:
                    settings=Settings.model_validate_json(request.form["payload"])
                else:
                    data=db.get("settings",load_settings(DEFAULT_CONFIG).model_dump(mode="json"))
                    def items(k): return [s.strip() for s in request.form.get(k,"").split(",") if s.strip()]
                    data.update(locations=items("locations"),remote_regions=items("remote_regions"),
                                roles=request.form.getlist("roles"),custom_titles=items("titles"),
                                target_level=request.form.get("target_level","entry-level"),
                                daily_submission_limit=int(request.form.get("daily_limit","20")),
                                employment_types=request.form.getlist("employment_types"),
                                timezone=request.form.get("timezone","Asia/Kolkata"))
                    settings=Settings.model_validate(data)
                db.set("settings",settings.model_dump(mode="json"))
                db.set("flags",{**db.get("flags",{}),"submit":False,"email":False})
            flash("Preferences saved; review and re-enable optional automation.")
        except (ValueError,KeyError): flash("Invalid preference JSON.")
        return redirect(url_for("index"))
    @app.post("/flags")
    @auth
    def flags_save():
        with database() as db:
            flags={k:request.form.get(k)=="yes" for k in ("scan","email","digest","submit","notifications")}
            if flags["submit"] and request.form.get("confirm_submit")!="yes":
                flags["submit"]=False
            if flags["email"] and request.form.get("confirm_email")!="yes":
                flags["email"]=False
            if flags["notifications"] and request.form.get("confirm_notifications")!="yes":
                flags["notifications"]=False
            ready=readiness(db.get("settings", {}))
            for key in ("submit","email","notifications"):
                if flags[key] and not ready[key]:
                    flags[key]=False
                    flash(key.title()+" remains paused until its integration is configured.")
            db.set("flags",flags)
        flash("Automation preferences saved.")
        return redirect(url_for("index"))
    @app.post("/run/<kind>")
    @auth
    def manual(kind):
        if kind not in ("scan","email","digest"): abort(404)
        with database() as db:
            # Manual scans only prepare unless persistent submission consent is enabled.
            if kind=="email" and not db.get("flags",{}).get("email"):
                flash("Enable approved-sender email sync first.")
            else:
                try: flash("Task result: "+json.dumps(run_task(db,kind,manual=True)))
                except Exception as e: flash("Task failed: "+type(e).__name__)
        return redirect(url_for("index"))
    @app.route("/api/task/<kind>",methods=["POST"])
    def schedule(kind):
        if kind not in ("scan","email","digest"): abort(404)
        if not configured() or os.getenv("VERCEL_ENV","production")!="production": abort(503)
        secret=os.environ["CRON_SECRET"]
        if not hmac.compare_digest(request.headers.get("Authorization",""),"Bearer "+secret): abort(403)
        with database() as db:
            # Vercel Schedules sends CloudEvents headers. Record platform deliveries
            # separately from manual API probes, after authenticating the request.
            scheduled_delivery=bool(request.headers.get("ce-id"))
            try:
                result=run_task(db,kind)
                if scheduled_delivery:
                    from .cloud_jobs import now
                    db.set("scheduled_"+kind,{"at":now(),"status":result.get("status","completed")})
                return jsonify(result)
            except Exception as e:
                from .cloud_jobs import now
                db.set("last_"+kind,{"at":now(),"result":{"error":type(e).__name__}})
                if scheduled_delivery:
                    db.set("scheduled_"+kind,{"at":now(),"status":"failed"})
                return jsonify({"status":"failed","error":type(e).__name__}),500
    @app.post("/status")
    @auth
    def status():
        if request.form.get("confirm")!="yes": abort(400)
        with database() as db:
            if request.form.get("job_id"):
                ok=manual_submitted(db,request.form["job_id"])
            else:
                ok=update_status(db,request.form["id"],request.form["status"])
        flash("Status recorded." if ok else "Could not update status.")
        return redirect(url_for("index"))
    @app.post("/email-confirm")
    @auth
    def email_confirm():
        if request.form.get("confirm")!="yes": abort(400)
        with database() as db: ok=confirm(db,request.form["key"])
        flash("Status confirmed." if ok else "Status not changed.")
        return redirect(url_for("index"))
    @app.get("/resume/<identifier>")
    @auth
    def download(identifier):
        with database() as db:
            row=next((x for x in list_applications(db) if x["id"]==identifier),None)
            if not row: abort(404)
            key=row["pdf_path"] or row["markdown_path"]
            payload=db.artifact(key)
        return send_file(BytesIO(payload),as_attachment=True,download_name="resume.pdf" if key.endswith(".pdf") else "resume.md")
    return app
