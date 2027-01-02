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
from . import accounts
from .cloud_db import CloudDB, Busy, database_ready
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
                      SESSION_COOKIE_SECURE=True,SESSION_COOKIE_SAMESITE="Lax",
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
            owner=hmac.compare_digest(session.get("authenticated",""),password_marker())
            if not owner and not verified_tenant(): return redirect(url_for("login"))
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
    def database(owner=False):
        if db_factory:
            return db_factory()
        tenant=None if owner else session.get("tenant_id")
        return CloudDB.open(os.environ["DATABASE_URL"],tenant_id=tenant)
    def limited():
        if app.testing: return
        address=(request.headers.get("x-vercel-forwarded-for") or request.remote_addr or "unknown").split(",")[0].strip()
        if not accounts.rate_limit(os.environ["DATABASE_URL"],address,app.secret_key):
            abort(429)
    def verified_tenant():
        tenant=session.get("tenant_id")
        token=session.get("access_token")
        if not tenant or not token: return False
        try:
            user=accounts.call("/user","GET",token=token)
            if accounts.identity(user)!=tenant: return False
            # Require a second factor whenever the account has a verified TOTP factor.
            factors=[f for f in user.get("factors",[]) if f.get("status")=="verified"]
            if factors and not session.get("mfa_verified"): return False
            return True
        except accounts.AuthError:
            try:
                fresh=accounts.call("/token?grant_type=refresh_token",payload={"refresh_token":session.get("refresh_token","")})
                if accounts.identity(fresh.get("user"))!=tenant: return False
                if any(f.get("status")=="verified" for f in fresh["user"].get("factors",[])) and not session.get("mfa_verified"):
                    return False
                session["access_token"]=fresh["access_token"]
                session["refresh_token"]=fresh["refresh_token"]
                return True
            except (accounts.AuthError,KeyError): return False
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
    @app.get("/health/ready")
    def health_ready():
        secret=os.getenv("CRON_SECRET", "")
        if not secret or not hmac.compare_digest(request.headers.get("Authorization", ""), "Bearer "+secret):
            abort(403)
        ready=configured() and accounts.configured() and database_ready(os.environ["DATABASE_URL"])
        return jsonify({"ready":bool(ready)}), 200 if ready else 503
    @app.route("/owner-login",methods=["GET","POST"])
    def owner_login():
        if not configured(): return render_template("cloud_login.html",configured=False),503
        if request.method=="POST":
            limited()
            if not hmac.compare_digest(request.form.get("csrf",""),csrf()): abort(403)
            if hmac.compare_digest(request.form.get("password","").encode(),os.environ["CLOUD_PASSWORD"].encode()):
                session.clear(); session["authenticated"]=password_marker(); session.permanent=True
                return redirect(url_for("index"))
            flash("Incorrect password.")
        return render_template("cloud_login.html",configured=True,csrf=csrf())
    def form_guard():
        limited()
        if not hmac.compare_digest(request.form.get("csrf",""),csrf()): abort(403)
    def establish(tokens):
        user=tokens.get("user",{})
        tenant=accounts.identity(user)
        if not tokens.get("access_token") or not tokens.get("refresh_token"):
            raise accounts.AuthError("Missing session")
        # Provision before granting access. The owner workspace is never selected by a user ID.
        session.clear()
        session["tenant_id"]=tenant
        session["access_token"]=tokens["access_token"]
        session["refresh_token"]=tokens["refresh_token"]
        factors=[f for f in user.get("factors",[]) if f.get("status")=="verified"]
        if factors:
            session["pending_factor"]=factors[0]["id"]
            return redirect(url_for("mfa_challenge"))
        session["mfa_verified"]=False
        register_tenant(tenant)
        session.permanent=True
        return redirect(url_for("index"))
    def register_tenant(tenant):
        if app.testing and db_factory: return
        with database() as db:
            if not db.get("settings"):
                db.set("settings",load_settings(DEFAULT_CONFIG).model_dump(mode="json"))
                db.set("flags",{"scan":False,"email":False,"digest":False,"submit":False,"notifications":False})
        with database(owner=True) as db:
            db.set("tenant:"+tenant,True)
    @app.get("/")
    def landing():
        return render_template("cloud_landing.html")
    @app.route("/login",methods=["GET","POST"])
    def login():
        if request.method=="POST":
            form_guard()
            try:
                tokens=accounts.call("/token?grant_type=password",payload={
                    "email":request.form.get("email","").strip(),"password":request.form.get("password","")})
                return establish(tokens)
            except (accounts.AuthError,KeyError,ValueError):
                session.clear()
                flash("Sign-in failed. Check your email, password and email verification.")
        return render_template("account_form.html",mode="login",auth_ready=accounts.configured(),csrf=csrf())
    @app.route("/signup",methods=["GET","POST"])
    def signup():
        if request.method=="POST":
            form_guard()
            password=request.form.get("password","")
            if len(password)<12: flash("Use at least 12 characters.")
            else:
                try:
                    verifier,challenge=accounts.pkce()
                    session["pkce"]=verifier
                    session["auth_flow"]="signup"
                    accounts.call("/signup"+accounts.redirect_query(),payload={
                        "email":request.form.get("email","").strip(),"password":password,
                        "code_challenge":challenge,"code_challenge_method":"s256"})
                    flash("If eligible, check your email to confirm your account.")
                    return redirect(url_for("login"))
                except accounts.AuthError:
                    session.pop("pkce",None)
                    flash("Registration could not be completed. Try again later.")
        return render_template("account_form.html",mode="signup",auth_ready=accounts.configured(),csrf=csrf())
    @app.route("/forgot-password",methods=["GET","POST"])
    def forgot_password():
        if request.method=="POST":
            form_guard()
            try:
                verifier,challenge=accounts.pkce()
                session["pkce"]=verifier
                session["auth_flow"]="recovery"
                accounts.call("/recover"+accounts.redirect_query(),payload={
                    "email":request.form.get("email","").strip(),"code_challenge":challenge,
                    "code_challenge_method":"s256"})
            except accounts.AuthError:
                session.pop("pkce",None)
            flash("If the account exists and email delivery is configured, check your inbox.")
            return redirect(url_for("login"))
        return render_template("account_form.html",mode="forgot",auth_ready=accounts.configured(),csrf=csrf())
    @app.get("/auth/callback")
    def auth_callback():
        verifier=session.pop("pkce",None)
        flow=session.pop("auth_flow",None)
        if not verifier or not request.args.get("code"):
            flash("This link has expired or was opened in a different browser.")
            return redirect(url_for("login"))
        try:
            tokens=accounts.call("/token?grant_type=pkce",payload={"auth_code":request.args["code"],"code_verifier":verifier})
            if flow=="recovery":
                accounts.identity(tokens.get("user"))
                session.clear()
                session["recovery_token"]=tokens["access_token"]
                return redirect(url_for("reset_password"))
            return establish(tokens)
        except (accounts.AuthError,KeyError,ValueError):
            flash("This link could not be verified. Request a new one.")
            return redirect(url_for("login"))
    @app.route("/reset-password",methods=["GET","POST"])
    def reset_password():
        if not session.get("recovery_token"): return redirect(url_for("forgot_password"))
        if request.method=="POST":
            form_guard()
            password=request.form.get("password","")
            if len(password)<12: flash("Use at least 12 characters.")
            else:
                try:
                    accounts.call("/user","PUT",{"password":password},session["recovery_token"])
                    session.clear()
                    flash("Password updated. Sign in to continue.")
                    return redirect(url_for("login"))
                except accounts.AuthError: flash("Password update failed. Request a new recovery link.")
        return render_template("account_form.html",mode="reset",auth_ready=True,csrf=csrf())
    @app.route("/mfa",methods=["GET","POST"])
    def mfa_challenge():
        factor=session.get("pending_factor")
        if not factor or not session.get("access_token"): return redirect(url_for("login"))
        if request.method=="POST":
            form_guard()
            try:
                from uuid import UUID
                factor=str(UUID(factor))
                token=session["access_token"]
                challenge=accounts.call("/factors/"+factor+"/challenge",payload={},token=token)
                tokens=accounts.call("/factors/"+factor+"/verify",payload={
                    "challenge_id":challenge["id"],"code":request.form.get("code","")},token=token)
                tenant=accounts.identity(tokens.get("user"))
                if tenant!=session.get("tenant_id"): raise accounts.AuthError("Identity mismatch")
                session["access_token"]=tokens["access_token"]
                session["refresh_token"]=tokens["refresh_token"]
                session["mfa_verified"]=True
                session.pop("pending_factor",None)
                register_tenant(tenant)
                session.permanent=True
                return redirect(url_for("index"))
            except (accounts.AuthError,KeyError,ValueError): flash("Verification failed. Try a new code.")
        return render_template("account_form.html",mode="mfa",auth_ready=True,csrf=csrf())
    @app.post("/account/mfa")
    @auth
    def enroll_mfa():
        if not session.get("tenant_id"): abort(403)
        try:
            factor=accounts.call("/factors",payload={"factor_type":"totp","friendly_name":"TradeMindset authenticator"},
                                 token=session["access_token"])
            from uuid import UUID
            session["pending_factor"]=str(UUID(factor["id"]))
            return render_template("mfa_setup.html",secret=factor["totp"]["secret"])
        except (accounts.AuthError,KeyError,ValueError):
            flash("Could not start authenticator setup.")
            return redirect(url_for("index"))
    @app.post("/logout")
    @auth
    def logout():
        session.clear()
        return redirect(url_for("login"))
    @app.get("/workspace")
    @auth
    def index():
        with database() as db:
            records=rows(db)
            jobs=[dict(r,job=Job.model_validate_json(r["job_json"])) for r in records if r["status"]!="filtered"]
            flags=db.get("flags",{})
            master=db.get("master")
            settings=db.get("settings",load_settings(DEFAULT_CONFIG).model_dump(mode="json"))
            return render_template("cloud_dashboard.html",csrf=csrf(),master=master,
                readiness=readiness(settings),is_tenant=bool(session.get("tenant_id")),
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
                if session.get("tenant_id") and any((settings.greenhouse_authorizations,settings.lever_authorizations,
                    settings.ashby_authorizations,settings.email_authorizations,settings.email_status_senders)):
                    raise ValueError("Employer and mailbox integrations require owner configuration")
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
            if session.get("tenant_id"):
                flags.update(submit=False,email=False,notifications=False)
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
        scheduled_delivery=bool(request.headers.get("ce-id"))
        with database(owner=True) as db:
            # Vercel Schedules sends CloudEvents headers. Manual probes remain distinct.
            try:
                result=run_task(db,kind)
                if scheduled_delivery:
                    from .cloud_jobs import now
                    db.set("scheduled_"+kind,{"at":now(),"status":result.get("status","completed")})
            except Exception as e:
                from .cloud_jobs import now
                db.set("last_"+kind,{"at":now(),"result":{"error":type(e).__name__}})
                if scheduled_delivery:
                    db.set("scheduled_"+kind,{"at":now(),"status":"failed"})
                return jsonify({"status":"failed","error":type(e).__name__}),500
            # Rotate one isolated account per scheduled scan to bound serverless time.
            tenant=None
            if kind=="scan" and scheduled_delivery and not app.testing:
                keys=[r[0] for r in db.conn.execute(
                    "SELECT key FROM cloud_state WHERE key LIKE 'tenant:%' ORDER BY key").fetchall()]
                if keys:
                    cursor=int(db.get("tenant_cursor",0)) % len(keys)
                    tenant=keys[cursor].split(":",1)[1]
                    db.set("tenant_cursor",(cursor+1)%len(keys))
        if tenant:
            try:
                with CloudDB.open(os.environ["DATABASE_URL"],tenant_id=tenant) as db:
                    # Account workspaces never use the owner's outbound credentials.
                    flags=db.get("flags",{})
                    db.set("flags",{**flags,"submit":False,"email":False,"notifications":False})
                    outcome=run_task(db,"scan")
                    from .cloud_jobs import now
                    db.set("scheduled_scan",{"at":now(),"status":outcome.get("status","completed")})
            except Exception:
                # The next rotation retries without exposing account information.
                app.logger.warning("Scheduled workspace scan failed; will retry.")
        return jsonify(result)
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
