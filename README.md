# Autonomous Resume & Job Tracking Agent

Local-first, evidence-constrained resume tailoring for Python, FinTech, and
Quant roles. Each final claim is bound to the master resume. No unsupported
skills, fake metrics, or invented work history are permitted.

## Quick start (macOS / Linux, Python 3.11+)

    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements.txt
    python -m unittest discover -s tests -v

If you use uv: use uv venv --python 3.11, activate the environment, and use
uv pip install -r requirements.txt.

### Personal setup

Save your **verified, private** structured resume as
data/master_resume.local.json. The personal bundle already includes this file.
It is ignored by Git intentionally. Copy it to this location after cloning
the repository. The sample data/master_resume.json is fictional and is used
only with an explicit --master argument.

The default CLI refuses to proceed if the personal master is missing; this
prevents accidentally using fictional details in a real application.

### Assess role readiness (no application or write)

    python -m src.main profiles
    python -m src.main assess
    python -m src.main assess --profile quant-dev
    python -m src.main assess --jd data/sample_jds/fintech.txt --role "FinTech Engineer"

The seven role baselines are illustrative, not actual job postings. They do
not predict recruitment or assess years of experience. Each role profiles
its own required/preferred skills. Assessment is read-only.

### Prepare a tailored resume from an actual JD

Save the employer's job description in a local text file (for privacy, use
private_jobs/). Then run:

    python -m src.main apply --jd private_jobs/jd.txt --company "Employer" --role "Python Backend Developer"

For a large master resume with many projects, add --compact to render up to
3 relevance-ranked projects and 15 ranked skills. All source facts are
verified first and the complete master-backed tailored object, rendered
selection, and omitted IDs remain in the private audit. Override the
limits with --max-projects and --max-skills. This is a rendering choice;
nothing is removed from the master and match scores still describe the
full master, not the shorter exported skill list. Review the compact result
against the specific job before sending.

Add --profile python, fintech, quant-dev, quant-research, execution,
market-maker, or quant-trader to override automatic title-based selection.

The role profile guides prioritization of source-supported skills and projects.
The displayed match score is based on the supplied job description, not the
profile baseline. The job description is never evidence of a skill.

For a fictional demonstration (optional):

    python -m src.main apply --master data/master_resume.json --jd data/sample_jd.txt --company "Acme Corp" --role "Python Intern"

### Batch prepare jobs

Create a private JSON manifest like data/sample_jobs.json. Each entry has
company, role, jd (path relative to the manifest), and optional profile.
Data/sample_jobs.json and the seven sample_jds are illustrative fixtures,
not real vacancies. Do not treat demo database entries as actual applications.

    python -m src.main batch --jobs private_jobs/jobs.json
    python -m src.main list
    python -m src.main list --json
    python -m src.main status --id YOUR_APPLICATION_ID --status submitted

Batch validates the manifest and deduplicates identical jobs in the same run.
Each successfully prepared entry is logged independently; it does not send
anything to employers. A subsequent run can intentionally create a revised
application.

### Role profiles

| Profile | Target |
|---|---|
| python | Python backend developer |
| fintech | FinTech software engineer |
| quant-dev | Quantitative developer |
| quant-research | Quantitative researcher |
| execution | Algorithmic execution trader |
| market-maker | Options market maker |
| quant-trader | Quantitative trader |

Profiles contain role-relevant keyword baselines; actual JDs take precedence.
Finance/trading keywords and programming skills are separate: mathematical
probability scores from a medical demo do not imply trading experience.

## Optional model

    cp .env.example .env

Set LLM_BASE_URL, LLM_MODEL and LLM_API_KEY in .env, then add --mode llm to
the apply or batch command. The HTTP client uses an OpenAI-compatible
/chat/completions endpoint; remote endpoints require HTTPS, and HTTP is
allowed only for localhost. Offline mode is the default and needs no key.

The model receives recognized keywords, role profile, allowed source skill
strings and approved bullet choices, not contact or education fields.
Source bullets may themselves contain private information: use offline mode
if they must remain local. The model selects from an enumerated plan only.
Invalid output or provider failure falls back safely to the verified offline
plan. Model tests use simulated provider responses; a live remote call
requires your provider credentials.

## Evidence and guardrails

- Strict Pydantic models with globally unique IDs.
- Every bullet comes from the master, with bounded meaning-preserving lead
  verb variants and exact evidence checks.
- Full skill list, labels and proficiency qualifiers are retained, including
  project-scoped skills. The summary draws from source facts and highlighted
  skills only. Old career-objective text can be stored separately in the source
  without forcing it onto resumes for different roles.
- Education, certificates, strengths, project roles and technology claims
  must match source metadata; unsupported changes fail closed.
- No arbitrary LLM-authored text reaches the final resume.
- The verifier rejects invented tools, metrics, experience, malformed IDs,
  cross-project skill borrowing, and tampered qualifications.
- The renderer independently checks the verified object before exporting.
- The audit JSON stores master fingerprint, source reference if supplied,
  original career objective, role profile, gap analysis, and every source
  bullet/variant pair.

Only explicitly declared source skills count toward the match score; distinct
concepts such as Java and JavaScript, and Git and GitHub, are not inferred.
The overall score is matched required plus matched preferred divided by all
unique detected required plus preferred terms. Required coverage is separate.
A score of N/A means no recognized requirements. The extraction is heuristic;
job-specific nuance, alternative qualifications, years of experience, and
context must be reviewed manually. Skill presence is not proof of proficiency.
The agent cannot independently verify real-world truth of a master resume.

## Files and tracker

Every apply creates a new application folder under output/:

- resume.md (editable Markdown; Jinja2 if installed, built-in simple fallback)
- resume.html (print-friendly single-column HTML)
- resume.pdf (ReportLab; optional, use --require-pdf to require it)
- audit.json (private source trace, not for employer submission)

SQLite default: output/applications.sqlite3. Each entry stores company,
role, role profile, scores, status, export paths, master fingerprint and
timestamps. Status values: prepared, submitted, interview, offer, rejected,
withdrawn. Status changes are manual. No automatic application submission.

The personal resume, private job descriptions, audit outputs, tracker,
credentials and generated personal examples are ignored in Git even when
the repository is private. Never force-add them. Use a separate private
local backup. The downloadable personalized bundle includes verified
personal examples for review. Its demo tracker is a snapshot; new local
runs create current machine-specific paths.

## Tests

    python -m unittest discover -s tests -v

Tests cover role classification, profile/actual-JD score separation, skill
qualifiers, missing skills, valid and adversarial model plans, provenance,
PDF fallback, batch preparation and SQLite tracking. The test suite uses
fictional source data and runs without provider credentials. Use GitHub
Actions CI to run the same tests on Python 3.11 and 3.12.

PDF is text-based for ATS parsing. For scripts beyond the default font
coverage, set RESUME_FONT_REGULAR and RESUME_FONT_BOLD to custom TrueType
font paths and inspect the exported PDF.
