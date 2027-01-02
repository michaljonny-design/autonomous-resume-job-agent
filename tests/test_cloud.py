import io
import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from src.cloud_app import create_cloud_app
from src.cloud_db import Adapter, Row
from src.resume_import import candidate_fields, extract_text, wizard_master
from src.discovery import Settings, Job
from src.submission import multipart
from src.cloud_jobs import run_task

class FakeDB:
    def __init__(self): self.data={}
    def get(self,k,d=None): return self.data.get(k,d)
    def set(self,k,v): self.data[k]=v

class CloudTests(unittest.TestCase):
    def setUp(self):
        self.db=FakeDB()
        self.env=patch.dict(os.environ,{"DATABASE_URL":"postgresql://dummy","CLOUD_PASSWORD":"p"*32,
             "CLOUD_SECRET":"s"*48,"CRON_SECRET":"c"*48,"VERCEL_ENV":"production"})
        self.env.start()
        self.addCleanup(self.env.stop)
        @contextmanager
        def factory(): yield self.db
        self.app=create_cloud_app(factory)
        self.app.testing=True
        self.client=self.app.test_client()
    def login(self):
        self.client.get("/login",base_url="https://localhost")
        with self.client.session_transaction() as s: token=s["csrf"]
        response=self.client.post("/owner-login",base_url="https://localhost",data={"csrf":token,"password":"p"*32})
        self.assertEqual(response.status_code,302)
        with self.client.session_transaction() as s:
            # after login CSRF is lazily created by dashboard; use an explicit test value
            s["csrf"]="token"
    def test_auth_fail_closed(self):
        self.assertEqual(self.client.get("/",base_url="https://localhost").status_code,200)
        self.assertEqual(self.client.get("/workspace",base_url="https://localhost").status_code,302)
        self.assertEqual(self.client.post("/api/task/scan").status_code,403)
        with patch.dict(os.environ,{"CLOUD_SECRET":""}):
            self.assertEqual(self.client.get("/owner-login").status_code,503)
    def test_account_forms_and_csrf(self):
        for path in ("/login","/signup","/forgot-password"):
            self.assertEqual(self.client.get(path,base_url="https://localhost").status_code,200)
            self.assertEqual(self.client.post(path,base_url="https://localhost",data={}).status_code,403)

    def test_account_identity_is_verified_and_cannot_select_owner(self):
        uid="11111111-1111-4111-8111-111111111111"
        user={"id":uid,"email_confirmed_at":"2027-01-01","factors":[]}
        self.client.get("/login",base_url="https://localhost")
        with self.client.session_transaction() as sess: token=sess["csrf"]
        with patch("src.accounts.call",return_value={"user":user,"access_token":"access","refresh_token":"refresh"}):
            response=self.client.post("/login",base_url="https://localhost",
                 data={"csrf":token,"email":"test@example.invalid","password":"test-password"})
        self.assertEqual(response.status_code,302)
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["tenant_id"],uid)
            self.assertNotIn("authenticated",sess)
        with patch("src.accounts.call",return_value={**user,"id":"22222222-2222-4222-8222-222222222222"}):
            self.assertEqual(self.client.get("/workspace",base_url="https://localhost").status_code,302)

    def test_unverified_email_and_mfa_are_not_authenticated(self):
        from src.accounts import identity,AuthError
        with self.assertRaises(AuthError): identity({"id":"11111111-1111-4111-8111-111111111111"})
        with self.client.session_transaction() as sess:
            sess["tenant_id"]="11111111-1111-4111-8111-111111111111"
            sess["access_token"]="test"
        user={"id":"11111111-1111-4111-8111-111111111111","email_confirmed_at":"now",
              "factors":[{"id":"factor","status":"verified"}]}
        with patch("src.accounts.call",return_value=user):
            self.assertEqual(self.client.get("/workspace",base_url="https://localhost").status_code,302)

    def test_scheduler_requires_authorization_and_setup(self):
        r=self.client.post("/api/task/scan",headers={"Authorization":"Bearer "+"c"*48})
        self.assertEqual(r.json,{"status":"setup_required"})
        self.assertEqual(self.client.post("/api/task/scan",headers={"Authorization":"Bearer wrong"}).status_code,403)
        with patch.dict(os.environ,{"VERCEL_ENV":"preview"}):
            self.assertEqual(self.client.post("/api/task/scan",headers={"Authorization":"Bearer "+"c"*48}).status_code,503)

    def test_readiness_requires_secret_and_checks_database(self):
        self.assertEqual(self.client.get("/health/ready").status_code,403)
        headers={"Authorization":"Bearer "+"c"*48}
        with patch("src.cloud_app.accounts.configured",return_value=True), patch("src.cloud_app.database_ready") as probe:
            probe.return_value=True
            self.assertEqual(self.client.get("/health/ready",headers=headers).json,{"ready":True})
            probe.assert_called_once_with("postgresql://dummy")
            probe.return_value=False
            self.assertEqual(self.client.get("/health/ready",headers=headers).status_code,503)
    def test_flags_require_csrf_and_consent(self):
        self.login()
        self.assertEqual(self.client.post("/flags",base_url="https://localhost",data={"scan":"yes"}).status_code,403)
        self.client.post("/flags",base_url="https://localhost",data={"csrf":"token","scan":"yes","submit":"yes","email":"yes"})
        self.assertTrue(self.db.get("flags")["scan"])
        self.assertFalse(self.db.get("flags")["submit"])
        self.assertFalse(self.db.get("flags")["email"])
    def test_scheduled_delivery_is_distinct_from_manual_probe(self):
        headers={"Authorization":"Bearer "+"c"*48}
        self.client.post("/api/task/scan",headers=headers)
        self.assertIsNone(self.db.get("scheduled_scan"))
        self.client.post("/api/task/scan",headers={**headers,"ce-id":"test-delivery"})
        self.assertEqual(self.db.get("scheduled_scan")["status"],"setup_required")

    def test_unconfigured_integrations_cannot_be_enabled(self):
        self.login()
        with patch.dict(os.environ, {"JOB_IMAP_HOST":"","JOB_IMAP_USER":"","JOB_IMAP_PASSWORD":"",
                                     "JOB_TELEGRAM_BOT_TOKEN":"","JOB_TELEGRAM_CHAT_ID":""}):
            self.client.post("/flags",base_url="https://localhost",data={
                "csrf":"token","scan":"yes","email":"yes","confirm_email":"yes",
                "submit":"yes","confirm_submit":"yes","notifications":"yes","confirm_notifications":"yes"})
        self.assertEqual(self.db.get("flags"),{"scan":True,"email":False,"digest":False,"submit":False,"notifications":False})

    def test_resume_import_requires_review(self):
        self.login()
        data={"csrf":"token","name":"Fictional User","email":"fictional@example.invalid","skills":"Python"}
        self.client.post("/master",base_url="https://localhost",data=data)
        self.assertIsNone(self.db.get("master"))
        self.client.post("/master",base_url="https://localhost",data={**data,"confirm":"yes"})
        self.assertEqual(self.db.get("master")["skills"],["Python"])
    def test_import_literal_candidates(self):
        draft=candidate_fields("Fictional User\nfictional@example.invalid\nSkills\nPython, SQL\nProjects\nKubernetes")
        self.assertEqual(draft["skills"],"Python\nSQL")
        self.assertNotIn("Kubernetes",draft["skills"])
        from docx import Document
        d=Document();d.add_paragraph("Fictional User");d.add_paragraph("Skills: Python")
        buf=io.BytesIO();d.save(buf)
        self.assertIn("Skills: Python",extract_text("resume.docx",buf.getvalue()))
    def test_multipart_ashby_file_field(self):
        body,_=multipart({"jobPostingId":"test"},b"%PDF-test","resume_1")
        self.assertIn(b'name="resume_1"; filename="resume.pdf"',body)
    def test_postgres_adapter(self):
        class Conn:
            def execute(self,sql,args=()): return sql,args
        a=Adapter(Conn())
        sql,params=a.execute("INSERT OR IGNORE INTO t VALUES(?)",("x",))
        self.assertEqual(sql,"INSERT INTO t VALUES(%s) ON CONFLICT DO NOTHING")
        self.assertEqual(params,("x",))
        self.assertEqual(Row({"x":1})[0],1)
    def test_paused_task(self):
        self.db.set("master",{"not":"read"})
        self.db.set("settings",{"not":"read"})
        self.assertEqual(run_task(self.db,"scan"),{"status":"paused"})

if __name__=="__main__": unittest.main()
