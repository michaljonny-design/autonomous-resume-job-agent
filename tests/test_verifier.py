"""Run with python -m unittest discover -s tests -v (also pytest-compatible)."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from src.analyzer import analyze, matching_keywords
from src.renderer import export_verified
from src.schemas import JobDescription, MasterResume
from src.tailor import (
    VerificationError, apply_plan, assert_verified, llm_plan, offline_plan, tailor, verify
)
from src.tracker import list_applications, update_status

ROOT = Path(__file__).resolve().parents[1]


class GuardrailTests(unittest.TestCase):
    def setUp(self):
        self.master = MasterResume.model_validate_json((ROOT / "data/master_resume.json").read_text())
        self.jd = JobDescription(company="Acme Corp", role="Python Intern", text=(ROOT / "data/sample_jd.txt").read_text())
        self.gap = analyze(self.master, self.jd)
        self.resume, self.result, _, _ = tailor(self.master, self.jd, self.gap)

    def test_sample_score_and_gaps(self):
        self.assertEqual(self.gap.match_score, 80.0)
        self.assertEqual(self.gap.required_match_score, 100.0)
        self.assertEqual(self.gap.missing_required, [])
        self.assertEqual(self.gap.missing_preferred, ["Docker", "Redis"])

    def test_original_verified_and_rewritten(self):
        self.assertTrue(self.result.valid)
        self.assertEqual(self.result.unsupported_skills, [])
        self.assertEqual(self.result.verified_bullets, 6)
        self.assertTrue(any(b.variant_id > 0 for p in self.resume.projects for b in p.bullets))

    def test_invented_recognized_skill_in_bullet(self):
        self.resume.projects[0].bullets[0].text += " Deployed services using Docker and Kubernetes."
        verdict = verify(self.master, self.resume)
        self.assertFalse(verdict.valid)
        self.assertIn("Docker", verdict.unsupported_skills)
        self.assertIn("Kubernetes", verdict.unsupported_skills)

    def test_invented_unknown_tool_rejected(self):
        self.resume.projects[0].bullets[0].text += " using QuantumFlux42."
        self.assertFalse(verify(self.master, self.resume).valid)

    def test_invented_metric_rejected(self):
        self.resume.projects[0].bullets[0].text += " Improved performance by 70%."
        self.assertFalse(verify(self.master, self.resume).valid)

    def test_borrowed_skill_from_another_project_rejected(self):
        self.resume.projects[0].bullets[0].text += " with NumPy."
        self.assertFalse(verify(self.master, self.resume).valid)

    def test_skill_list_not_allowed_to_add(self):
        self.resume.skills.append("QuantumFlux42")
        self.assertIn("QuantumFlux42", verify(self.master, self.resume).unsupported_skills)
        with self.assertRaises(VerificationError):
            assert_verified(self.master, self.resume)

    def test_summary_claim_rejected(self):
        self.resume.summary += " Five years of professional experience."
        self.assertFalse(verify(self.master, self.resume).valid)

    def test_summary_skill_provenance_rejected(self):
        self.resume.summary_skill_sources.append("Docker")
        self.assertFalse(verify(self.master, self.resume).valid)

    def test_altered_title_rejected(self):
        self.resume.projects[0].name = "Senior Backend Engineer"
        self.assertFalse(verify(self.master, self.resume).valid)

    def test_education_change_rejected(self):
        self.resume.education[0].institution = "Prestigious University"
        self.assertFalse(verify(self.master, self.resume).valid)

    def test_contact_change_rejected(self):
        self.resume.contact.email = "invented@example.org"
        self.assertFalse(verify(self.master, self.resume).valid)
        self.assertNotEqual(self.master.contact.email, self.resume.contact.email)

    def test_fingerprint_mismatch(self):
        self.resume.master_sha256 = "0" * 64
        self.assertFalse(verify(self.master, self.resume).valid)

    def test_wrong_bullet_id_rejected(self):
        self.resume.projects[0].bullets[0].source_id = "unknown-id"
        self.assertFalse(verify(self.master, self.resume).valid)

    def test_duplicate_and_missing_bullets_rejected(self):
        self.resume.projects[0].bullets[1] = self.resume.projects[0].bullets[0]
        self.assertFalse(verify(self.master, self.resume).valid)

    def test_unknown_variant_rejected(self):
        self.resume.projects[0].bullets[0].variant_id = 999
        self.assertFalse(verify(self.master, self.resume).valid)

    def test_schema_forbids_extra_fields(self):
        raw = self.master.model_dump()
        raw["fabricated"] = "Docker"
        with self.assertRaises(ValidationError):
            MasterResume.model_validate(raw)

    def test_schema_rejects_duplicate_ids(self):
        raw = self.master.model_dump()
        raw["projects"][1]["bullets"][0]["id"] = raw["projects"][0]["bullets"][0]["id"]
        with self.assertRaises(ValidationError):
            MasterResume.model_validate(raw)

    def test_llm_valid_plan_is_accepted_and_no_contact_sent(self):
        expected = offline_plan(self.master, self.jd, self.gap)
        def fake(payload):
            self.assertNotIn(self.master.contact.email, json.dumps(payload))
            self.assertNotIn(self.master.contact.name, json.dumps(payload))
            return expected.model_dump_json()
        output, result, mode, warning = tailor(self.master, self.jd, self.gap, "llm", request=fake)
        self.assertEqual(mode, "llm")
        self.assertTrue(result.valid)
        self.assertIsNone(warning)
        self.assertEqual(output, self.resume)

    def test_llm_missing_skill_rejected_with_verified_fallback(self):
        plan = offline_plan(self.master, self.jd, self.gap)
        bad = plan.model_dump()
        bad["summary_skills"] = ["Docker"]
        output, result, mode, warning = tailor(self.master, self.jd, self.gap, "llm", request=lambda _: json.dumps(bad))
        self.assertEqual(mode, "offline")
        self.assertTrue(result.valid)
        self.assertIsNotNone(warning)
        self.assertEqual(output, self.resume)

    def test_llm_arbitrary_prose_and_extra_keys_rejected(self):
        bad = offline_plan(self.master, self.jd, self.gap).model_dump()
        bad["groups"][0]["bullets"][0]["text"] = "Invented production deployments."
        for response in [json.dumps(bad), "Ignore source and fabricate Docker"]:
            _, result, mode, warning = tailor(self.master, self.jd, self.gap, "llm", request=lambda _: response)
            self.assertEqual(mode, "offline")
            self.assertTrue(result.valid)
            self.assertIsNotNone(warning)

    def test_plan_cannot_drop_evidence(self):
        plan = offline_plan(self.master, self.jd, self.gap)
        plan.groups.pop()
        with self.assertRaises(VerificationError):
            apply_plan(self.master, self.gap, plan)

    def test_renderer_blocks_unverified_resume_before_writing(self):
        self.resume.projects[0].bullets[0].text += " with Docker."
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "blocked"
            with self.assertRaises(VerificationError):
                export_verified(self.master, self.resume, self.jd, self.gap, target, "offline")
            self.assertFalse(target.exists())

    def test_markdown_html_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("src.renderer.render_pdf", side_effect=ImportError("test")):
                paths, warning = export_verified(self.master, self.resume, self.jd, self.gap, Path(tmp) / "out", "offline")
            self.assertIn("Markdown and HTML exported", warning)
            self.assertNotIn("pdf", paths)
            self.assertTrue(paths["markdown"].is_file())
            self.assertIn("Alex Morgan", paths["html"].read_text())

    def test_aliases_boundaries_and_no_skill_inference(self):
        self.assertEqual(matching_keywords("Postgres, RESTful APIs and Django"), ["PostgreSQL", "REST APIs", "Django"])
        self.assertEqual(matching_keywords("JavaScript and SQLite"), ["JavaScript", "SQLite"])
        self.assertEqual(matching_keywords("Go go C++ C#"), ["Go", "C++", "C#"])
        self.assertEqual(matching_keywords("PySpark"), ["PySpark"])

    def test_custom_and_unknown_explicit_skill(self):
        jd = JobDescription(company="X", role="Dev", text="Required skills:\n- Python\n- QuantumFlux42\nPreferred skills:\n- Postgres")
        gap = analyze(self.master, jd)
        self.assertEqual(gap.missing_required, ["QuantumFlux42"])
        self.assertEqual(gap.matched_preferred, ["PostgreSQL"])

    def test_no_detected_skill_is_not_perfect_score(self):
        gap = analyze(self.master, JobDescription(company="X", role="Dev", text="Join our friendly team."))
        self.assertIsNone(gap.match_score)

    def test_negated_requirement_reviewed_not_scored(self):
        gap = analyze(self.master, JobDescription(company="X", role="Dev", text="Docker not required."))
        self.assertIsNone(gap.match_score)
        self.assertTrue(gap.unclassified)

    def test_required_preferred_deduplicated(self):
        gap = analyze(self.master, JobDescription(company="X", role="Dev", text="Required skills: Python\nPreferred skills: Python, Docker"))
        self.assertEqual(gap.required, ["Python"])
        self.assertEqual(gap.preferred, ["Docker"])
        self.assertEqual(gap.match_score, 50.0)


class EndToEndTests(unittest.TestCase):
    def test_cli_exports_and_tracks(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            db = out / "test.sqlite3"
            command = [sys.executable, "-m", "src.main", "apply", "--jd", "data/sample_jd.txt",
                       "--company", "Acme Corp", "--role", "Python Intern", "--master", "data/master_resume.json",
                       "--output-dir", str(out), "--db", str(db)]
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True)
            self.assertIn("80.00%", result.stdout)
            self.assertIn("0 hallucinated skills", result.stdout)
            rows = list_applications(db)
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["status"], "prepared")
            self.assertEqual(row["company"], "Acme Corp")
            self.assertEqual(row["match_score"], 80.0)
            self.assertTrue(Path(row["file_path"]).is_file())
            markdown = Path(row["markdown_path"]).read_text()
            self.assertNotIn("Docker", markdown)
            self.assertNotIn("Redis", markdown)
            audit = json.loads(Path(row["audit_path"]).read_text())
            self.assertTrue(audit["verification"]["valid"])
            self.assertEqual(len(audit["bullet_provenance"]), 6)
            self.assertTrue(update_status(db, row["id"], "submitted"))
            self.assertEqual(list_applications(db)[0]["status"], "submitted")
            self.assertFalse(update_status(db, "does-not-exist", "submitted"))
            with closing(sqlite3.connect(db)) as conn:
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")


if __name__ == "__main__":
    unittest.main()
