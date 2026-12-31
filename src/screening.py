"""Conservative relevance screening. Keyword overlap is not qualification."""
from __future__ import annotations

import re
from dataclasses import dataclass
from .discovery import Job, Settings
from .profiles import resolve_profile
from .schemas import GapAnalysis, JobDescription, MasterResume
from .analyzer import analyze

ENTRY = re.compile(r"\b(intern(?:ship)?|graduate|new grad|entry[- ]level|junior|trainee|fresher[s]?|early career|apprentice|associate|engineer i|developer i)\b", re.I)
SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|lead|manager|director|head|architect|vp|vice president|engineer i{2,3}|developer i{2,3}|engineer [2-9]|developer [2-9])\b", re.I)
OTHER = re.compile(r"\b(sales|recruiter|marketing|human resources|customer success|account manager|account executive|business development|instructor|trainer|teaching|product manager|designer|frontend|front.end|legal|compliance officer)\b", re.I)
TECH = re.compile(r"\b(software|backend|back.end|developer|programmer|coding|full.stack|automation engineer|data engineer|analytics engineer|systems engineer)\b", re.I)
YEARS = re.compile(r"\b(\d{1,2})\s*(?:\+|[-–]\s*\d{1,2}|to\s*\d{1,2})?\s*(?:years?|yrs?)\b", re.I)
ATTESTATION = re.compile(r"\b(?:work authori[sz]ation|authori[sz]ed to work|visa sponsorship|citizenship|security clearance|right to work|must be eligible|relocat(?:e|ion)|graduat(?:e|ion) (?:in|by|date|year)|ph\.?d\.?|doctorate|salary expectations?|notice period|background check|drug test|consent|certif(?:y|ication)|attest|no ai|without ai)\b", re.I)
FOREIGN = re.compile(r"\b(?:US only|USA|United States|UK only|United Kingdom|Canada|Europe|EU only|Australia|Singapore|Hong Kong|Dubai|UAE|EMEA|LATAM)\b", re.I)
SCAM = re.compile(r"\b(?:application fee|pay (?:an? |the )?(?:fee|deposit)|upfront payment|buy equipment|processing fee|send money)\b", re.I)


@dataclass
class Screening:
    profile: str
    relevant: bool
    auto_eligible: bool
    reason: str
    gap: GapAnalysis | None = None


def screen(job: Job, master: MasterResume, settings: Settings) -> Screening:
    profile = resolve_profile("auto", job.title)
    text = job.description
    if re.search(r"\b(?:sharepoint|share point|o365|office 365|salesforce|sap|field engineer|network engineer|support engineer|hardware engineer|ai/ml engineer|machine learning engineer)\b",job.title,re.I) and not re.search(r"\bpython\b|\bbackend\b|\bquant\b",job.title,re.I):
        return Screening("generic",False,False,"Outside target software/trading specialization")
    if profile == "generic" and ENTRY.search(job.title) and re.search(r"\b(?:agentic ai|ai agent|software engineering)\b",job.title,re.I) and re.search(r"\bpython\b",text,re.I) and re.search(r"\b(?:software engineering|backend|develop|build)\b",text,re.I):
        profile = "python"
    if profile == "generic" and TECH.search(job.title):
        if re.search(r"\bpython\b|\bfastapi\b|\bdjango\b", text, re.I):
            profile = "fintech" if job.domain == "fintech" else "python"
        elif job.domain == "quant" and re.search(r"\b(trading|quantitative|market making|execution)\b", text, re.I):
            profile = "quant-dev"
        elif job.domain == "fintech" and re.search(r"\b(payments?|fintech|financial software|banking|trading systems)\b", text, re.I):
            profile = "fintech"
    # A generic "quant" or finance business title must still be a technical/trading role.
    if profile not in settings.roles or OTHER.search(job.title) or SENIOR.search(job.title):
        return Screening(profile, False, False, "Outside target roles or seniority")
    if not (TECH.search(job.title) or (profile == "python" and ENTRY.search(job.title) and re.search(r"\b(?:agentic ai|ai agent)\b",job.title,re.I)) or re.search(r"\b(python|quant(?:itative)?|trad(?:er|ing)|market mak(?:er|ing)|execution|fintech|payments?)\b", job.title, re.I)):
        return Screening(profile, False, False, "Not a technical or trading role")
    if SCAM.search(text):
        return Screening(profile, False, False, "Payment/fee language; inspect independently")
    location = job.location + " " + job.workplace
    pune = "Pune" in settings.locations and bool(re.search(r"\bpune\b", job.location, re.I))
    remote = "Remote" in settings.locations and bool(re.search(r"\bremote\b|work from home", location, re.I))
    if not (pune or remote):
        return Screening(profile, False, False, "Not listed as Pune or remote")
    if remote and not pune and FOREIGN.search(job.location + " " + job.title) and not re.search(r"\bindia\b", job.location + " " + job.title, re.I):
        return Screening(profile, False, False, "Remote listing restricted to a different region")
    if re.search(r"\b(contract|freelance|part.time|temporary)\b", job.employment, re.I):
        return Screening(profile, False, False, "Not full-time or internship")
    # Clearly higher-experience qualifications are outside the user-selected level,
    # even when keyword coverage is high. Preferred experience still goes to review.
    for line in text.splitlines():
        if not re.search(r"\b(preferred|nice[- ]to[- ]have|a plus|desirable)\b",line,re.I) and re.search(r"\b(experience|professional|commercial|industry|employment|working)\b",line,re.I):
            if any(int(m.group(1)) >= 2 for m in YEARS.finditer(line)):
                return Screening(profile,False,False,"Explicit 2+ years of experience outside entry-level scope")
    jd = JobDescription(company=job.company, role=job.title, profile=profile, text=text)
    gap = analyze(master, jd)
    if gap.match_score is not None and gap.match_score < settings.min_match or gap.required_match_score is not None and gap.required_match_score < settings.min_required_match:
        return Screening(profile, False, False, "Below configured skill-match threshold", gap)
    reasons = []
    if remote and not pune and not (re.search(r"\b(?:india|worldwide|anywhere in the world)\b", job.location, re.I) or re.search(r"\b(?:remote (?:work )?(?:in|from|within) india|india[- ,]+remote|work from anywhere in india|open to candidates (?:located )?in india)\b",text,re.I)):
        reasons.append("Remote eligibility for India unclear")
    if not ENTRY.search(job.title + " " + job.employment) and not re.search(r"\b(?:freshers? welcome|no (?:prior|professional) experience (?:is )?required|entry.level (?:role|position)|0\s*[-–]\s*[12]\s*years)\b", text, re.I):
        reasons.append("Entry-level eligibility not explicit")
    if not re.search(r"\b(?:intern(?:ship)?|full[- ]?time|permanent)\b", job.title + " " + job.employment + " " + text, re.I):
        reasons.append("Full-time or internship status not explicit")
    for line in text.splitlines():
        if YEARS.search(line) and re.search(r"\b(experience|professional|commercial|industry|employment|working)\b", line, re.I):
            if any(int(m.group(1)) >= 1 for m in YEARS.finditer(line)):
                reasons.append("Professional experience requirement needs review"); break
    if ATTESTATION.search(text):
        reasons.append("Eligibility, consent or attestation language needs review")
    # Degree completion, education level, skill depth and unknown requirements are not inferred.
    if re.search(r"\b(?:degree|bachelor|master.s|B\.?(?:Tech|E)\b|M\.?Tech|graduat(?:ed|ion)|enrolled|student|university|academic|GPA|CGPA)\b", text, re.I):
        reasons.append("Education/graduation condition needs review")
    if gap.match_score is None or gap.required_match_score is None:
        reasons.append("Insufficient recognized required skills")
    if gap.missing_required:
        reasons.append("Unsupported required skills")
    if gap.unclassified:
        reasons.append("Unclassified requirement text")
    if re.search(r"\b(?:expert|advanced|proficien(?:t|cy)|production.grade|production experience|hands.on experience|proven experience|strong experience)\b", text, re.I):
        reasons.append("Skill-depth requirement needs review")
    # Scope qualifiers may indicate study/project exposure, not job-level proficiency.
    if any(re.search(r"\b(?:learning|in progress|introductory|beginner|familiarity|exposure|AI.assisted|not professional|not production)\b", master.skill_notes.get(s, ""), re.I) for s in master.skills if s.casefold() in {x.casefold() for x in gap.matched_required}):
        reasons.append("Source skills include limited or project-only scope")
    return Screening(profile, True, not reasons, "; ".join(dict.fromkeys(reasons)) or "Entry-level, location and recognized skills pass conservative screening", gap)
