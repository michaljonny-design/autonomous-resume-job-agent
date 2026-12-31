"""Role-aware regressions with fictional fixtures only."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from src.analyzer import analyze, matching_keywords
from src.profiles import PROFILES, profile_text, resolve_profile
from src.schemas import MasterResume, JobDescription, Project, SourceBullet
from src.tailor import tailor, verify, VerificationError
from src.renderer import export_verified
from src.tracker import list_applications

ROOT = Path(__file__).resolve().parents[1]

class RoleTests(unittest.TestCase):
    def setUp(self):
        self.master = MasterResume.model_validate_json((ROOT / "data/master_resume.json").read_text())
        self.master.skill_notes = {"Python": "Foundational"}
        self.master.projects[0].role = "Academic contributor"
        self.master.projects[0].technologies = ["Python", "SQL"]
        self.master.strengths = ["Collaborative project work."]
    
    def test_profile_auto_selection(self):
        for role, expected in [
            ("Python Backend Developer", "python"), ("FinTech Software Engineer", "fintech"),
            ("Quantitative Developer", "quant-dev"), ("Quantitative Researcher", "quant-research"),
            ("Algorithmic Execution Trader", "execution"), ("Options Market Maker", "market-maker"),
            ("Quantitative Trader", "quant-trader"),
        ]:
            self.assertEqual(resolve_profile("auto", role), expected)

    def test_explicit_profile_overrides_title(self):
        self.assertEqual(resolve_profile("fintech", "Software Engineer"), "fintech")

    def test_profile_gaps_are_never_added(self):
        for profile in PROFILES:
            if profile == "generic":
                continue
            jd = JobDescription(company="Fictional", role=PROFILES[profile].title, profile=profile, text=profile_text(profile))
            gap = analyze(self.master, jd)
            result, verdict, _, _ = tailor(self.master, jd, gap)
            self.assertTrue(verdict.valid)
            self.assertEqual(set(result.skills), set(self.master.skills))
            self.assertEqual(result.skill_notes, self.master.skill_notes)

    def test_qualified_skill_notes_preserved(self):
        jd = JobDescription(company="Fictional", role="Python Developer", profile="python", text="Required skills: Python")
        resume, _, _, _ = tailor(self.master, jd, analyze(self.master, jd))
        self.assertIn("Python (Foundational)", resume.summary)
        resume.skill_notes["Python"] = "Expert"
        self.assertFalse(verify(self.master, resume).valid)

    def test_role_and_technologies_cannot_be_fabricated(self):
        jd = JobDescription(company="Fictional", role="Quant Developer", profile="quant-dev", text="Required skills: Python")
        resume, _, _, _ = tailor(self.master, jd, analyze(self.master, jd))
        resume.projects[0].role = "Lead Quant Engineer"
        resume.projects[0].technologies.append("Bloomberg Terminal")
        self.assertFalse(verify(self.master, resume).valid)

    def test_profile_does_not_change_actual_score(self):
        jd1 = JobDescription(company="Fictional", role="Software Developer", text="Required skills: Python, Docker", profile="generic")
        jd2 = jd1.model_copy(update={"profile": "quant-dev"})
        self.assertEqual(analyze(self.master, jd1).match_score, analyze(self.master, jd2).match_score)

    def test_no_financial_inference_from_medical_risk(self):
        self.assertNotIn("Risk management", matching_keywords("medical risk bands"))

    def test_quant_keyword_detection(self):
        text = "Required skills: Python, NumPy, options pricing, market microstructure, FIX protocol"
        gap = analyze(self.master, JobDescription(company="Fictional", role="Quant", text=text))
        self.assertIn("Options pricing", gap.missing_required)
        self.assertIn("Fix protocol", gap.missing_required)
        self.assertIn("Market microstructure", gap.missing_required)

    def test_batch_creates_multiple_distinct_prepared_applications(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            db = output / "applications.sqlite3"
            r = subprocess.run([sys.executable, "-m", "src.main", "batch", "--jobs", "data/sample_jobs.json",
                "--master", "data/master_resume.json", "--output-dir", str(output), "--db", str(db)],
                cwd=ROOT, check=True, capture_output=True, text=True)
            self.assertIn("Prepared 3 unique applications", r.stdout)
            rows = list_applications(db)
            self.assertEqual(len(rows), 3)
            self.assertEqual({r["profile"] for r in rows}, {"python", "fintech", "quant-dev"})
            self.assertTrue(all(r["status"] == "prepared" for r in rows))

    def test_project_metadata_affects_relevance_without_fabricating_skills(self):
        self.master.projects = [
            Project(id="generic-long", name="General exercises", technologies=[], bullets=[
                SourceBullet(id=f"generic-{i}", text="Practiced Python exercises.") for i in range(8)
            ]),
            Project(id="financial-api", name="Financial portfolio backend API",
                    technologies=["Python","FastAPI","SQL","REST APIs"],
                    bullets=[SourceBullet(id="finance-1", text="Portfolio API prototype with database records.")]),
        ]
        jd = JobDescription(company="Fictional", role="FinTech Engineer", profile="fintech",
                            text="Required skills: Python, FastAPI, SQL, REST APIs")
        gap = analyze(self.master, jd)
        self.assertEqual(gap.match_score, 100.0)
        resume, verdict, _, _ = tailor(self.master, jd, gap)
        self.assertTrue(verdict.valid)
        self.assertEqual(resume.projects[0].source_id, "financial-api")
        self.assertEqual(set(resume.skills), set(self.master.skills))

    def test_compact_projection_keeps_full_source_audit(self):
        jd = JobDescription(company="Fictional", role="Python Backend Developer",
                            text=profile_text("python"), profile="python")
        gap = analyze(self.master, jd)
        resume, verdict, _, _ = tailor(self.master, jd, gap)
        with tempfile.TemporaryDirectory() as tmp:
            paths, _ = export_verified(self.master, resume, jd, gap, Path(tmp) / "compact", "offline",
                                       max_projects=1, max_skills=5)
            audit = json.loads(paths["audit"].read_text())
            self.assertTrue(audit["verification"]["valid"])
            self.assertEqual(audit["verification"]["verified_bullets"], verdict.verified_bullets)
            self.assertEqual(audit["tailored_resume"], resume.model_dump(mode="json"))
            self.assertEqual(len(audit["rendered_resume"]["projects"]), 1)
            self.assertEqual(len(audit["rendered_resume"]["skills"]), 5)
            self.assertEqual(len(audit["render_selection"]["omitted_project_ids"]), 1)
            for skill in audit["rendered_resume"]["skills"]:
                self.assertIn(skill, resume.skills)
                self.assertEqual(audit["rendered_resume"]["skill_notes"].get(skill), resume.skill_notes.get(skill))
            self.assertTrue(set(resume.summary_skill_sources) <= set(audit["rendered_resume"]["skills"]))
            self.assertEqual(audit["master_sha256"], self.master.fingerprint())

    def test_compact_does_not_bypass_full_verification(self):
        jd = JobDescription(company="Fictional", role="Python Developer", text="Required skills: Python")
        gap = analyze(self.master, jd)
        resume, _, _, _ = tailor(self.master, jd, gap)
        resume.projects[-1].name = "Invented hidden project"
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(VerificationError):
                export_verified(self.master, resume, jd, gap, Path(tmp) / "compact", "offline",
                                max_projects=1, max_skills=5)
            self.assertFalse((Path(tmp) / "compact").exists())

    def test_invalid_compact_limits_fail_before_export(self):
        jd = JobDescription(company="Fictional", role="Python Developer", text="Required skills: Python")
        gap = analyze(self.master, jd)
        resume, _, _, _ = tailor(self.master, jd, gap)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                export_verified(self.master, resume, jd, gap, Path(tmp) / "compact", "offline",
                                max_projects=0)
            self.assertFalse((Path(tmp) / "compact").exists())

    def test_assess_is_read_only(self):
        r = subprocess.run([sys.executable, "-m", "src.main", "assess", "--master", "data/master_resume.json", "--profile", "quant-dev", "--json"],
                           cwd=ROOT, check=True, capture_output=True, text=True)
        values = json.loads(r.stdout)
        self.assertEqual(values[0]["source"], "illustrative role baseline")
        self.assertEqual(values[0]["profile"], "quant-dev")

if __name__ == "__main__":
    unittest.main()
