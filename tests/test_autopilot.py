"""Offline, fictional employer fixtures: no real application or network request."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.discovery import Job, Source, Settings, GreenhouseAuthorization, EmailAuthorization, fetch_jobs, load_settings
from src.schemas import MasterResume
from src.screening import screen
from src import pipeline_store as store
from src.autopilot import run_cycle, verify_prepared_record
from src.submission import Submission, ReviewRequired, greenhouse_form, email_explicit, prepare_submission
from src.tracker import list_applications

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_SETTINGS = load_settings(ROOT / "config/autopilot.example.json")
SETTINGS = EXAMPLE_SETTINGS.model_copy(update={"locations":["Pune","Remote"],"remote_regions":["India"],"timezone":"Asia/Kolkata"})
MASTER = MasterResume.model_validate_json((ROOT / "data/master_resume.json").read_text())
SOURCE = Source(provider="greenhouse",board="fictional",company="Fictional Employer")
AUTH = GreenhouseAuthorization(board="fictional",company="Fictional Employer",api_key_env="GREENHOUSE_FICTIONAL_API_KEY",first_name="Alex",last_name="Morgan")

def job(i=1, **kwargs):
    data = dict(provider="greenhouse",board="fictional",external_id=str(i),company="Fictional Employer",title="Python Developer Intern",
                location="Pune, India",employment="Internship",description="Required skills:\nPython\nSQL",
                apply_url=f"https://job-boards.greenhouse.io/fictional/jobs/{i}")
    return Job(**(data|kwargs))

def form(j, **kwargs):
    questions = [{"required":True,"fields":[{"name":name,"type":typ}]} for name,typ in
                 [("first_name","input_text"),("last_name","input_text"),("email","input_text"),("resume","input_file")]]
    return dict(id=int(j.external_id),title=j.title,content=j.description,questions=questions)|kwargs


class DiscoveryTests(unittest.TestCase):
    def test_default_preferences(self):
        self.assertEqual(EXAMPLE_SETTINGS.locations,["Remote"])
        self.assertEqual(EXAMPLE_SETTINGS.remote_regions,[])
        self.assertEqual(EXAMPLE_SETTINGS.timezone,"UTC")
        self.assertEqual(SETTINGS.daily_submission_limit,20)
        self.assertEqual(len(SETTINGS.roles),7)
        self.assertFalse(SETTINGS.greenhouse_authorizations)
    def test_greenhouse_normalization(self):
        jobs, skipped=fetch_jobs(SOURCE,lambda url:{"jobs":[{"id":1,"title":"Python Developer Intern","location":{"name":"Pune"},"content":"&lt;p&gt;Python&lt;/p&gt;","absolute_url":"https://job-boards.greenhouse.io/fictional/jobs/1"},{}]})
        self.assertEqual(len(jobs),1)
        self.assertEqual(skipped,1)
        self.assertEqual(jobs[0].description,"Python")
    def test_lever_normalization(self):
        src=SOURCE.model_copy(update={"provider":"lever"})
        jobs,_=fetch_jobs(src,lambda url:[{"id":"x","text":"Python Intern","categories":{"location":"Remote, India","commitment":"Internship"},"descriptionPlain":"Python","lists":[{"text":"Required skills","content":"<li>SQL</li>"}],"applyUrl":"https://jobs.lever.co/fictional/x/apply"}])
        self.assertIn("SQL",jobs[0].description)
        self.assertEqual(jobs[0].employment,"Internship")
    def test_ashby_unlisted(self):
        src=SOURCE.model_copy(update={"provider":"ashby"})
        raw={"title":"Intern","id":"x","location":"India","isRemote":True,"descriptionPlain":"Python","applyUrl":"https://jobs.ashbyhq.com/fictional/x/application"}
        jobs,_=fetch_jobs(src,lambda url:{"jobs":[raw,raw|{"isListed":False}]})
        self.assertEqual(len(jobs),1)
        self.assertEqual(jobs[0].workplace,"Remote")
    def test_canonical_tracking_params(self):
        self.assertEqual(job(apply_url="https://example.com/jobs/1?utm_source=x").canonical_url,job(apply_url="https://example.com/jobs/1?utm_source=y").canonical_url)
        self.assertNotEqual(job(apply_url="https://example.com/careers?gh_jid=1").canonical_url,job(apply_url="https://example.com/careers?gh_jid=2").canonical_url)


class ScreeningTests(unittest.TestCase):
    def test_entry_pune(self):
        fit=screen(job(),MASTER,SETTINGS)
        self.assertTrue(fit.relevant)
        self.assertTrue(fit.auto_eligible,fit.reason)
        self.assertEqual(fit.gap.match_score,100)
    def test_remote_unknown_manual(self):
        fit=screen(job(location="Remote"),MASTER,SETTINGS)
        self.assertTrue(fit.relevant)
        self.assertFalse(fit.auto_eligible)
    def test_remote_india(self):
        self.assertTrue(screen(job(location="India - Remote"),MASTER,SETTINGS).auto_eligible)
    def test_non_target(self):
        for j in [job(location="Mumbai"),job(location="Remote, United States"),job(title="Senior Python Developer"),job(title="Sales Executive"),job(employment="Part-time"),job(description="Required skills:\nPython\n3 years of professional experience")]:
            self.assertFalse(screen(j,MASTER,SETTINGS).relevant)
    def test_years_education_unknown(self):
        j=job(description="Required skills:\nPython\nSQL\n1 year professional experience\nMust be eligible to work in India")
        fit=screen(j,MASTER,SETTINGS)
        self.assertTrue(fit.relevant)
        self.assertFalse(fit.auto_eligible)
        self.assertIn("experience",fit.reason)
    def test_missing_skills_prevents_auto(self):
        fit=screen(job(description="Required skills:\nPython\nSQL\nKubernetes"),MASTER,SETTINGS)
        self.assertTrue(fit.relevant)
        self.assertFalse(fit.auto_eligible)
    def test_unknown_employment(self):
        self.assertFalse(screen(job(title="Junior Python Developer",employment=""),MASTER,SETTINGS).auto_eligible)


class SubmissionTests(unittest.TestCase):
    def test_form_basic_only(self):
        endpoint,values=greenhouse_form(job(),MASTER,AUTH,lambda url:form(job()))
        self.assertIn("/jobs/1",endpoint)
        self.assertEqual(values["first_name"],"Alex")
    def test_required_question_blocks(self):
        j=job()
        data=form(j)
        data["questions"].append({"required":True,"fields":[{"name":"question_123","type":"input_text"}]})
        with self.assertRaises(ReviewRequired):
            greenhouse_form(j,MASTER,AUTH,lambda url:data)
    def test_privacy_blocks(self):
        with self.assertRaises(ReviewRequired):
            greenhouse_form(job(),MASTER,AUTH,lambda url:form(job(),data_compliance=[{"requires_consent":True}]))
    def test_changed_jd_blocks(self):
        with self.assertRaises(ReviewRequired):
            greenhouse_form(job(),MASTER,AUTH,lambda url:form(job(),content="New description"))
    def test_email_requires_explicit_positive_instruction(self):
        self.assertTrue(email_explicit(job(description="Please email your resume to careers@example.invalid"),"careers@example.invalid"))
        self.assertFalse(email_explicit(job(description="Do not email your resume to careers@example.invalid"),"careers@example.invalid"))
        self.assertFalse(email_explicit(job(description="Contact: careers@example.invalid"),"careers@example.invalid"))
    def test_no_authority_no_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf=Path(tmp)/"resume.pdf"; pdf.write_bytes(b"%PDF-1.4 test")
            with self.assertRaises(ReviewRequired):
                prepare_submission(job(),MASTER,SETTINGS,pdf)
    def test_greenhouse_authorized_mock_send(self):
        calls=[]
        def fake(url,**kwargs):
            calls.append((url,kwargs))
            return {"success":True} if kwargs else form(job())
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ",{"GREENHOUSE_FICTIONAL_API_KEY":"test-key"}):
            pdf=Path(tmp)/"resume.pdf"; pdf.write_bytes(b"%PDF-1.4 test")
            settings=SETTINGS.model_copy(update={"greenhouse_authorizations":[AUTH]})
            channel=prepare_submission(job(),MASTER,settings,pdf,get=fake)
            self.assertEqual(len(calls),1)
            self.assertIn("acknowledged",channel.send())
            self.assertEqual(len(calls),2)
            self.assertIn(b"%PDF-",calls[1][1]["data"])
            self.assertIn("Authorization",calls[1][1]["headers"])


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
        self.db=self.path/"app.sqlite3"
        self.sent=[]
    def cycle(self,jobs,submit=False,channel=None,settings=SETTINGS):
        def make_channel(j,m,s,p):
            def send():
                self.sent.append(j.key)
                return "Fictional acknowledged application"
            return Submission("mock",send)
        return run_cycle(MASTER,settings,[SOURCE],self.db,self.path/"resumes",submit=submit,
                         fetch=lambda s:(jobs,0),prepare_channel=channel or make_channel)
    def test_prepare_then_submit_dedupe(self):
        result=self.cycle([job(),job()],False)
        self.assertEqual(result["prepared"],1)
        self.assertEqual(self.sent,[])
        self.assertEqual(list_applications(self.db)[0]["status"],"prepared")
        result=self.cycle([job()],True)
        self.assertEqual(result["submitted"],1)
        self.cycle([job()],True)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(list_applications(self.db)[0]["status"],"submitted")
        row=store.rows(self.db)[0]
        self.assertEqual(row["status"],"submitted")
        audit=json.loads(Path(row["audit_path"]).read_text())
        self.assertTrue(audit["verification"]["valid"])
        self.assertEqual(audit["verification"]["unsupported_skills"],[])
    def test_compact_large_master_verified_before_send(self):
        master=MASTER.model_copy(deep=True)
        master.skills.extend(["Fictional Tool "+str(i) for i in range(10)])
        def channel(j,m,s,p):
            return Submission("mock",lambda: "Fictional acknowledgment")
        stats=run_cycle(master,SETTINGS,[SOURCE],self.db,self.path/"resumes",submit=True,
                        fetch=lambda s:([job()],0),prepare_channel=channel)
        self.assertEqual(stats["submitted"],1)
        row=store.rows(self.db)[0]
        audit=json.loads(Path(row["audit_path"]).read_text())
        self.assertEqual(len(audit["rendered_resume"]["skills"]),15)
        self.assertTrue(verify_prepared_record(master,audit))
        audit["rendered_resume"]["skills"][0]="Invented tool"
        with self.assertRaises(ReviewRequired):
            verify_prepared_record(master,audit)

    def test_daily_cap(self):
        settings=SETTINGS.model_copy(update={"daily_submission_limit":1})
        self.cycle([job(),job(2,title="Python Intern")],True,settings=settings)
        self.assertEqual(len(self.sent),1)
        self.cycle([job(),job(2,title="Python Intern")],True,settings=settings)
        self.assertEqual(len(self.sent),1)
    def test_uncertain_never_retried(self):
        def bad(j,m,s,p):
            def send():
                self.sent.append(j.key)
                raise TimeoutError()
            return Submission("mock",send)
        self.cycle([job()],True,bad)
        self.cycle([job()],True,bad)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(store.rows(self.db)[0]["status"],"uncertain")
        self.assertEqual(list_applications(self.db)[0]["status"],"prepared")
        self.assertTrue(store.manual_submitted(self.db,job().key))
        self.assertEqual(list_applications(self.db)[0]["status"],"submitted")
    def test_manual_queue_for_ineligible(self):
        self.cycle([job(location="Remote")],True)
        self.assertFalse(self.sent)
        self.assertEqual(store.rows(self.db)[0]["status"],"review")
    def test_tamper_blocks_send(self):
        self.cycle([job()])
        row=store.rows(self.db)[0]
        Path(row["pdf_path"]).write_bytes(b"modified")
        self.cycle([job()],True)
        self.assertFalse(self.sent)
        self.assertIn("checksum",store.rows(self.db)[0]["reason"])
    def test_changed_posting_blocks_send(self):
        self.cycle([job()])
        self.cycle([job(description="Required skills:\nPython\nSQL\nGit")],True)
        self.assertFalse(self.sent)
        self.assertIn("changed",store.rows(self.db)[0]["reason"])
    def test_no_send_if_board_unavailable(self):
        self.cycle([job()])
        def unavailable(s): raise TimeoutError()
        result=run_cycle(MASTER,SETTINGS,[SOURCE],self.db,self.path/"resumes",submit=True,fetch=unavailable)
        self.assertEqual(result["failed_boards"],1)
        self.assertFalse(self.sent)

if __name__=="__main__": unittest.main()
