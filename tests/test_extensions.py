"""Offline fixtures for new discovery, dashboard, email and submission components."""
import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from email.message import EmailMessage
from email.utils import format_datetime
from unittest.mock import patch
from src.discovery import Source, fetch_jobs, LeverAuthorization
from src.submission import prepare_submission, ReviewRequired
from src.dashboard import create_app
from src.email_status import classify, process_header, suggestions, confirm
from src.tracker import log_application, update_status, list_applications
from src.schemas import JobDescription
from src.analyzer import analyze
from tests.test_autopilot import MASTER, SETTINGS

class Extensions(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def test_remotive(self):
        src=Source(provider="remotive",board="global",company="Remotive")
        raw={"jobs":[{"id":1,"company_name":"Example","title":"Python Intern","candidate_required_location":"India","job_type":"full_time","description":"<p>Python</p>","url":"https://remotive.com/remote-jobs/software-dev/example-1"}]}
        jobs,skipped=fetch_jobs(src,get=lambda _:raw)
        self.assertEqual(skipped,0)
        self.assertEqual(jobs[0].company,"Example")
        self.assertEqual(jobs[0].workplace,"Remote")
        with self.assertRaises(ReviewRequired):
            pdf=self.root/"resume.pdf";pdf.write_bytes(b"%PDF-test")
            prepare_submission(jobs[0],MASTER,SETTINGS,pdf)

    def test_arbeitnow(self):
        src=Source(provider="arbeitnow",board="europe",company="Arbeitnow")
        raw={"data":[{"slug":"example","company_name":"Example","title":"Python Developer","location":"Berlin","remote":False,"job_types":["Full-time"],"description":"Python","url":"https://www.arbeitnow.com/jobs/example"}]}
        jobs,skipped=fetch_jobs(src,get=lambda _:raw)
        self.assertEqual(skipped,0)
        self.assertEqual(jobs[0].provider,"arbeitnow")

    def test_lever_exact_authorization(self):
        src=Source(provider="lever",board="example",company="Example")
        raw={"id":"example-1","text":"Python Intern","categories":{"location":"Pune","commitment":"Internship"},"descriptionPlain":"Python","applyUrl":"https://jobs.lever.co/example/example-1/apply"}
        job=fetch_jobs(src,get=lambda _:[raw])[0][0]
        auth=LeverAuthorization(board=job.board,company=job.company,external_id=job.external_id,job_fingerprint=job.fingerprint,
                               api_key_env="LEVER_EXAMPLE_API_KEY",confirmed_basic_form=True)
        settings=SETTINGS.model_copy(update={"lever_authorizations":[auth]})
        pdf=self.root/"resume.pdf";pdf.write_bytes(b"%PDF-test")
        def fake(url,**kw):
            return {"ok":True,"applicationId":"fictional"} if kw else raw
        with patch.dict("os.environ",{"LEVER_EXAMPLE_API_KEY":"fictional-key"}):
            self.assertIn("acknowledged",prepare_submission(job,MASTER,settings,pdf,get=fake).send())
            with self.assertRaises(ReviewRequired):
                prepare_submission(job,MASTER,settings,pdf,get=lambda _:dict(raw,text="Changed"))

    def test_dashboard_safe_local(self):
        app=create_app(self.root);app.testing=True
        with app.test_client() as c:
            response=c.get("/")
            self.assertEqual(response.status_code,200)
            self.assertIn(b"Job Agent",response.data)
            self.assertEqual(c.post("/scan").status_code,403)
            self.assertEqual(c.get("/",headers={"Host":"malicious.test"}).status_code,403)
            self.assertEqual(c.get("/resume/unknown").status_code,404)

    def test_dashboard_master_save(self):
        import re
        app=create_app(self.root);app.testing=True
        with app.test_client() as c:
            token=re.search(rb'name="csrf" value="([^"]+)"',c.get("/").data)[1].decode()
            r=c.post("/save/master",data={"csrf":token,"payload":MASTER.model_dump_json(),"confirm":"yes"})
            self.assertEqual(r.status_code,302)
            self.assertTrue((self.root/"data/master_resume.local.json").exists())

    def test_email_conservative(self):
        self.assertEqual(classify("Interview invitation — Python Intern"),"interview")
        self.assertIsNone(classify("Interview invitation cancelled"))
        self.assertIsNone(classify("Offer update"))
        db=self.root/"app.sqlite3"
        p=self.root/"r.md";p.write_text("example")
        jd=JobDescription(company="Example",role="Python Intern",text="Python")
        log_application(db,"test",jd,analyze(MASTER,jd),{"markdown":p,"html":p,"audit":p},"offline",MASTER.fingerprint())
        update_status(db,"test","submitted")
        settings=SETTINGS.model_copy(update={"email_status_senders":[__import__("src.discovery",fromlist=["EmailStatusSender"]).EmailStatusSender(company="Example",address="hiring@example.invalid")]})
        msg=EmailMessage()
        msg["From"]="hiring@example.invalid";msg["Subject"]="Interview invitation — Python Intern"
        msg["Date"]=format_datetime(datetime.now(timezone.utc)+timedelta(seconds=2));msg["Message-ID"]="<fictional@example.invalid>"
        self.assertEqual(process_header(db,settings,msg.as_bytes()),"review")
        self.assertEqual(process_header(db,settings,msg.as_bytes()),"duplicate")
        self.assertEqual(list_applications(db)[0]["status"],"submitted")
        self.assertTrue(confirm(db,suggestions(db)[0]["message_key"]))
        self.assertEqual(list_applications(db)[0]["status"],"interview")
