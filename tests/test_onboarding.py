"""New-user tests run entirely against fictional temporary files."""
import json
import tempfile
import unittest
from pathlib import Path
from src.discovery import Settings, load_settings
from src.onboarding import collect_master, collect_settings, initialize, configure
from src.screening import screen
from src.schemas import MasterResume
from tests.test_autopilot import job, MASTER, SETTINGS

def answers(*values):
    it=iter(values)
    return lambda prompt: next(it)


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.master=self.root/"master.local.json"
        self.config=self.root/"prefs.local.json"

    def test_guided_master_preserves_facts(self):
        reader=answers("Taylor Example","taylor@example.invalid","London, UK","","","",
                       "Python | coursework","SQL","","y","BSc","Example College","2025","","n",
                       "y","Example API","Student contributor","2026","Python, SQL","Implemented a local API for a class project.","","n",
                       "n","n")
        master=collect_master(reader)
        self.assertEqual(master.contact.name,"Taylor Example")
        self.assertEqual(master.skill_notes,{"Python":"coursework"})
        self.assertEqual(master.projects[0].bullets[0].text,"Implemented a local API for a class project.")
        self.assertEqual(master.projects[0].role,"Student contributor")
        self.assertFalse(master.experience)

    def test_import_resume_and_custom_preferences(self):
        source=self.root/"source.json"; source.write_text(MASTER.model_dump_json())
        reader=answers("y","London, Remote","UK","none","Data Analyst","any","3","full-time","Europe/London","50","60","5","120")
        self.assertEqual(initialize(self.master,self.config,source,read=reader),0)
        self.assertEqual(MasterResume.model_validate_json(self.master.read_text()).fingerprint(),MASTER.fingerprint())
        settings=load_settings(self.config)
        self.assertEqual(settings.locations,["London","Remote"])
        self.assertEqual(settings.custom_titles,["Data Analyst"])
        self.assertEqual(settings.daily_submission_limit,5)
        self.assertFalse(settings.email_authorizations)

    def test_decline_facts_creates_no_files(self):
        source=self.root/"source.json"; source.write_text(MASTER.model_dump_json())
        self.assertEqual(initialize(self.master,self.config,source,read=answers("n")),1)
        self.assertFalse(self.master.exists())
        self.assertFalse(self.config.exists())

    def test_existing_files_never_overwritten(self):
        self.master.write_text(MASTER.model_dump_json())
        self.config.write_text(SETTINGS.model_dump_json())
        before=(self.master.read_bytes(),self.config.read_bytes())
        self.assertEqual(initialize(self.master,self.config,read=answers()),0)
        self.assertEqual(before,(self.master.read_bytes(),self.config.read_bytes()))
        with self.assertRaises(ValueError):
            initialize(self.master,self.config,self.master,read=answers())

    def test_legacy_config_preserves_india_preferences(self):
        raw=json.loads(SETTINGS.model_dump_json())
        raw.pop("remote_regions"); raw.pop("timezone")
        self.config.write_text(json.dumps(raw))
        cfg=load_settings(self.config)
        self.assertEqual(cfg.remote_regions,["India"])
        self.assertEqual(cfg.timezone,"Asia/Kolkata")

    def test_config_empty_roles_requires_custom_titles(self):
        with self.assertRaises(ValueError):
            Settings(locations=["Remote"])
        with self.assertRaises(ValueError):
            Settings(locations=["Remote"],custom_titles=["Data Analyst"],timezone="Not/AZone")

    def test_configure_preserves_authorizations(self):
        raw=SETTINGS.model_dump(mode="json")
        raw["email_authorizations"]=[{"company":"Fictional Employer","address":"careers@example.invalid"}]
        self.config.write_text(json.dumps(raw))
        reader=answers("London","python","","entry-level","1","full-time","Europe/London","55","65","10","60","y")
        self.assertEqual(configure(self.config,read=reader),0)
        cfg=load_settings(self.config)
        self.assertEqual(cfg.locations,["London"])
        self.assertEqual(cfg.email_authorizations[0].address,"careers@example.invalid")


class GlobalScreeningTests(unittest.TestCase):
    def test_city_outside_india(self):
        cfg=SETTINGS.model_copy(update={"locations":["Berlin"],"remote_regions":[]})
        self.assertTrue(screen(job(location="Berlin, Germany"),MASTER,cfg).auto_eligible)
        self.assertFalse(screen(job(location="Pune, India"),MASTER,cfg).relevant)

    def test_remote_regions_match_case_insensitive(self):
        cfg=SETTINGS.model_copy(update={"locations":["remote"],"remote_regions":["UK"]})
        self.assertTrue(screen(job(location="Remote - United Kingdom"),MASTER,cfg).auto_eligible)
        self.assertFalse(screen(job(location="Remote - India"),MASTER,cfg).relevant)
        self.assertFalse(screen(job(location="Remote"),MASTER,cfg).auto_eligible)

    def test_unknown_region_never_sends(self):
        cfg=SETTINGS.model_copy(update={"locations":["Remote"],"remote_regions":[]})
        self.assertFalse(screen(job(location="Remote - India"),MASTER,cfg).auto_eligible)
        self.assertTrue(screen(job(location="Remote worldwide"),MASTER,cfg).auto_eligible)

    def test_custom_nontechnical_job(self):
        cfg=SETTINGS.model_copy(update={"locations":["London"],"roles":[],"custom_titles":["Accountant"],"employment_types":["full-time"],
                                         "target_level":"any","max_required_experience_years":5})
        fit=screen(job(title="Accountant",employment="Full-time",location="London",description="Required skills:\nSQL"),MASTER,cfg)
        self.assertTrue(fit.relevant)
        self.assertEqual(fit.profile,"generic")

    def test_explicit_experience_and_contract_remain_manual(self):
        cfg=SETTINGS.model_copy(update={"target_level":"any","max_required_experience_years":5,"employment_types":["contract"]})
        fit=screen(job(title="Senior Python Developer",employment="Contract",description="Required skills:\nPython\n3 years professional experience"),MASTER,cfg)
        self.assertTrue(fit.relevant)
        self.assertFalse(fit.auto_eligible)
        self.assertIn("experience",fit.reason)

if __name__=="__main__": unittest.main()
