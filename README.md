# Autonomous Resume & Job Tracking Agent

A local-first Python application for discovering jobs, matching requirements against a truthful master resume, generating job-specific resumes, and tracking applications. It is designed around Python, FinTech and Quant career paths, with support for custom job titles and manual tailoring for any role.

**No required API subscription.** Offline tailoring and public employer feeds work without a model API key. Nothing is submitted by default.

## Quick start — clone or download

Want scheduled cloud operation instead? See [Cloud deployment (v2.0)](#cloud-deployment-v20).

- [Open the dashboard](#launch-or-update-the-dashboard)
- [Set up your personal workspace](#create-your-personal-workspace)
- [Enable unattended operation](#unattended-operation-checklist)
- [Configure authorized submissions](#optional-authorized-submissions)
- [Set up email tracking](#email-status-tracking)

**Requirements:** Python 3.11 or newer and internet access for the initial installation. Git is optional.

Clone the repository:

```bash
git clone https://github.com/michaljonny-design/autonomous-resume-job-agent.git
cd autonomous-resume-job-agent
```

Or select **Code → Download ZIP** on GitHub, extract it, and open a terminal in the extracted folder.

### macOS / Linux

```bash
python3 scripts/setup.py --demo
```

### Windows (PowerShell)

```powershell
py -3.11 scripts/setup.py --demo
```

The cross-platform bootstrap creates a local `.venv`, installs the requirements, and runs a **fictional, offline demonstration**. No accounts, personal resume or model credentials are needed. The demo creates a PDF (when available), Markdown, HTML, verification audit and separate demonstration SQLite database under `output/demo/`. It never discovers or submits real applications.

Use Python 3.11+ on your machine; if Windows has a different supported Python version, use the corresponding `py -3.12` (or `python`) command.

### Create your personal workspace

After the demo, run the guided setup. You can also install and configure in one command using `python3 scripts/setup.py --init` (macOS/Linux) or `py -3.11 scripts/setup.py --init` (Windows).

| Action | macOS/Linux | Windows PowerShell |
|---|---|---|
| First-time setup | `.venv/bin/python -m src.main init` | `.venv\Scripts\python.exe -m src.main init` |
| Validate | `.venv/bin/python -m src.main validate` | `.venv\Scripts\python.exe -m src.main validate` |
| Change preferences | `.venv/bin/python -m src.main configure` | `.venv\Scripts\python.exe -m src.main configure` |
| Discover and prepare | `.venv/bin/python -m src.main autopilot` | `.venv\Scripts\python.exe -m src.main autopilot` |
| Review jobs | `.venv/bin/python -m src.main queue` | `.venv\Scripts\python.exe -m src.main queue` |

The setup asks for your actual contact information, skills and skill qualifiers, education, projects, work or independent experience, certifications, and search preferences. Optional unknown facts can be left blank. Confirm the source facts before they are saved. Existing files are never overwritten by `init`.

**Already have a structured resume?** Import a verified JSON or YAML file:

```bash
python -m src.main init --import-master /path/to/your-master.json
```

Activate the virtual environment first for commands using plain `python`: `source .venv/bin/activate` on macOS/Linux, or `.\.venv\Scripts\Activate.ps1` in PowerShell. Activation is optional if you use the full interpreter paths above. See [master resume schema](data/master_resume.json) for a fictional example; never use fictional details for a real application. A PDF or DOCX can be used as a reference while entering verified facts in the wizard; it is not automatically parsed or interpreted as proof of facts.

Your files stay locally under ignored paths:

* `data/master_resume.local.json` — your source resume
* `data/private/autopilot.local.json` — your search preferences and authorized channel allowlists
* `output/` — generated resumes, private audits and SQLite database
* `.env` — optional model/provider credentials, not needed for offline mode

The sample resume and sample job descriptions in Git are entirely fictional. Never add your actual resume, credentials, applications or exports to Git, even in a private fork. Do not force-add them. The setup refuses to overwrite your master on subsequent runs.

## Launch or update the dashboard

Open a terminal in the repository folder. For an existing Git clone, activate the project's virtual environment first (`source .venv/bin/activate` on macOS/Linux or `.\.venv\Scripts\Activate.ps1` on Windows PowerShell), then run:

```bash
git pull
python -m pip install -r requirements.txt
python -m src.main dashboard
```

If using a downloaded ZIP, skip `git pull`; use the latest ZIP from [GitHub Releases](https://github.com/michaljonny-design/autonomous-resume-job-agent/releases), retaining your private data separately when upgrading. For first-time setup without a virtual environment, follow the bootstrap commands above.

**[Open the dashboard → http://127.0.0.1:8765](http://127.0.0.1:8765)** after the server starts. Keep the terminal running; press Ctrl+C to stop it.

For normal daily use, start the dashboard with `python -m src.main dashboard`; the installation and update commands are only needed when initially setting up or updating.

The dashboard runs only on loopback, with CSRF protection, and uses your existing local master, preferences and SQLite tracking database. You can edit validated resume/settings JSON, start a background discovery pass, search the review queue, download resumes, record manual submissions and update statuses. Never expose this local-only dashboard to the internet. Credentials belong in the ignored `.env` file. The original CLI remains available.

### Additional feeds

The default registry now includes **Remotive** (worldwide remote listings; delayed public data with six-hour local caching) and **Arbeitnow** (latest European postings, first page). Each listing links to and identifies its source. These aggregators are discovery-only: independently verify the employer and apply using the attributed link. No automatic applications or email applications are sent from aggregated listings. Boards may be unavailable, location-restricted or contain few relevant roles.

- [Remotive API documentation](https://github.com/remotive-com/remote-jobs-api)
- [Arbeitnow job board API](https://www.arbeitnow.com/blog/job-board-api)

### Lever authorized submission

Lever requires the employer-issued posting API key. Additionally, Lever's public API does not expose custom questions. Only each exact posting explicitly confirmed by the employer to require **basic contact and resume only**, with no custom questions or consents, may be allowlisted in `lever_authorizations` in private settings. Copy board, company, posting ID and fingerprint from the dashboard's authorization details (or `queue --json`) and configure:

```json
{"board":"example","company":"Example Employer","external_id":"verified-posting-id","job_fingerprint":"64-character-original-posting-sha256","api_key_env":"LEVER_EXAMPLE_API_KEY","confirmed_basic_form":true}
```

The fingerprint must be the actual 64-character hexadecimal value. Set the employer-issued key in .env. The code refetches and verifies the specific posting; any change or unconfirmed acknowledgment blocks or flags the send. The normal eligibility, durable deduplication and daily limit apply; no real employer API credential is included. See the [official Lever API](https://github.com/lever/postings-api).

### Email status tracking

Add explicit employer sender mappings in private settings:

```json
"email_status_senders": [{"company":"Example Employer","address":"hiring@example.invalid"}]
```

Set `JOB_IMAP_HOST`, `JOB_IMAP_USER` (must match master email) and `JOB_IMAP_PASSWORD` (authorized app credential) in .env. The dashboard's **Sync email** button or `python -m src.main email-sync` reads recent message headers only via TLS and read-only IMAP; no message bodies, replies or deletion. Exact configured sender, job title, timestamp and an explicit interview/rejection/offer subject are required for a suggestion. Verify the actual email before clicking Record status; no automatic hiring outcome is inferred from an unauthenticated email header. No mailbox credentials or messages are included in the repo.

## Cloud deployment (v2.0)

The local edition still works exactly as before: clone/download and use `python -m src.main dashboard`. Cloud mode is an **optional single-owner workspace**. Never deploy the local dashboard publicly, and never add real resumes, credentials or application exports to Git.

### Free Vercel + PostgreSQL setup

1. Fork or clone this repository and import it into a personal Vercel Hobby project using the Flask framework. The included `app.py` is the separate cloud entrypoint.
2. Create a dedicated free Supabase or Neon PostgreSQL database. Using its SQL editor as the database administrator, create a dedicated login role (with a strong unique password) and private schema, then grant only usage/create on that schema. Do not expose it to Supabase's public Data API:
   ```sql
   CREATE ROLE job_agent_app LOGIN PASSWORD 'REPLACE_WITH_A_STRONG_UNIQUE_PASSWORD';
   CREATE SCHEMA job_agent_private;
   REVOKE ALL ON SCHEMA job_agent_private FROM PUBLIC;
   GRANT USAGE, CREATE ON SCHEMA job_agent_private TO job_agent_app;
   GRANT CONNECT ON DATABASE postgres TO job_agent_app;
   ```
   On Supabase additionally revoke access from `anon` and `authenticated`. Use a direct or **session pooler** PostgreSQL connection, not transaction pooling, because the cloud worker uses a session advisory lock. Copy the exact host from your provider's connection dialog; use TLS (`sslmode=require`).
3. In Vercel → Project → Settings → Environment Variables configure production-only `DATABASE_URL`, a unique `CLOUD_PASSWORD` (at least 24 characters), `CLOUD_SECRET` and `CRON_SECRET` (at least 32 random characters each). Keep all values secret. Redeploy. The authenticated app creates its private tables automatically. `/health` reports configuration presence only, not database connectivity.
4. Open the deployment's login page, sign in, and use the guided setup or import a verified master JSON. PDF/DOCX import extracts readable text and literal candidate skills for review; manually verify education/projects/experience and edit any incorrect extraction. No facts are silently accepted and scanned PDFs require manual entry. Save search preferences and confirm separate automation toggles.
5. Vercel Schedules beta runs discovery in rotating groups of up to four boards every two hours, email header sync every 30 minutes and a daily summary at 20:15 Asia/Kolkata. All schedules are inactive in the application until you opt in. Uncertain submissions are never retried automatically. Cloud execution is periodic, not a persistent process; a full sweep of all 28 default sources needs multiple runs. Verify schedule execution history in Vercel. Free tier quotas and beta availability can change.
6. For authorized applications and read-only inbox tracking, add the same employer/SMTP/IMAP credentials described below to production environment variables. For optional count-only Telegram alerts, create a personal bot/chat and configure `JOB_TELEGRAM_BOT_TOKEN` and `JOB_TELEGRAM_CHAT_ID`; explicitly enable notifications. No applicant or employer details are sent in alerts. Missing credentials leave that feature inactive. All automatic sends require approved channels, eligibility checks and your explicit opt-in.

The cloud mode persists application records, attempt claims, settings and generated files in PostgreSQL; no persistent filesystem is assumed. It uses an exclusive database lock to avoid overlapping tasks and a 100 MB artifact safety cap. Review uncertain/failed rows manually and back up the private database. Use a separate deployment/database for each owner; this is not a public multi-user SaaS. A paid service is not required for offline/local use, but provider quotas or external credentials can restrict cloud functionality.

### Ashby authorized submission

In private settings add `ashby_authorizations` entries with `board`, `company`, `external_id` (posting UUID), `job_fingerprint` (the exact 64-character fingerprint), `api_key_env` (a dedicated `ASHBY_*_API_KEY`), and `confirmed_basic_form: true`. An employer must explicitly authorize this exact posting and issue a key with jobsRead/candidatesWrite permissions. The adapter refetches the posting and its actual form definition; only the exact standard name/email/resume fields with no survey forms are accepted. Any other form or unsupported posting remains manual. See [Ashby's careers page API guide](https://developers.ashbyhq.com/docs/creating-a-custom-careers-page).

## How it works

1. **Discover:** read public published openings from official employer Greenhouse, Lever and Ashby APIs.
2. **Screen:** compare role, location, employment type, experience requirements and keyword coverage; uncertain eligibility goes to review.
3. **Tailor:** prioritize relevant source-supported skills, projects and bullets using a deterministic offline selector or optional constrained model plan.
4. **Verify:** every bullet is traceable to a source ID; no unsupported skills, invented work history, fake metrics or qualifications.
5. **Render:** ATS-oriented single-column PDF, Markdown, HTML and private source/evidence audit.
6. **Track:** durable SQLite discovery, screening, artifact history, deduplication and application statuses.
7. **Submit, optionally:** only through an explicitly authorized employer channel, after fresh form, artifact and eligibility checks.

## Configure your search

Run `python -m src.main configure` anytime. It updates your private preferences and preserves any existing authorized channel settings. The public example in `config/autopilot.example.json` is a generic starting point, **not a requirement to use any particular location**. Specify your own cities/countries plus `Remote` as appropriate. Confirm actual remote-work regions; unclear eligibility goes to the review queue.

| Profile | Target role |
|---|---|
| python | Python backend developer |
| fintech | FinTech software engineer |
| quant-dev | Quantitative developer |
| quant-research | Quantitative researcher |
| execution | Algorithmic execution trader |
| market-maker | Options market maker |
| quant-trader | Quantitative trader |

You can choose built-in profiles, custom job title keywords (such as `Data Analyst`), or both. Choose entry-level or any seniority, the maximum stated years of required experience to include, desired employment types, remote regions, time zone, match thresholds, submission ceiling and polling interval. These are preferences, not evidence of your qualifications. Senior roles, ambiguous contract/part-time terms, positive experience requirements, unsupported requirements and other unresolved qualifications are still reviewed manually.

The starter registry in `config/job_sources.json` contains curated technology, FinTech and quantitative trading employer boards, with an India-oriented selection. It is **not** comprehensive worldwide search coverage. Add other verified employer boards using the following format:

```json
[
  {
    "provider": "greenhouse",
    "board": "your-verified-employer-board-token",
    "company": "Employer Name",
    "domain": "technology"
  }
]
```

Save your custom registry as `data/private/job_sources.local.json` and pass:

```bash
python -m src.main autopilot --sources data/private/job_sources.local.json
```

Allowed providers: `greenhouse`, `lever`, `ashby`, `remotive`, `arbeitnow` (the last two are discovery-only; see the default source registry). Domain: `technology`, `fintech`, `quant`. Use actual employer-published board identifiers; fake example tokens above will not work. No scraping of login-gated job boards, CAPTCHA handling or guessed applicant endpoints is implemented.

## Run and track

```bash
python -m src.main autopilot                 # one prepare-only discovery pass
python -m src.main autopilot --watch         # repeat at configured interval
python -m src.main queue                     # review links, reasons, PDF paths and job IDs
python -m src.main queue --all --json         # include filtered/submitted jobs
python -m src.main list                      # application ledger
python -m src.main list --json
```

After actually submitting through an employer website, record it using the job ID shown by `queue`:

```bash
python -m src.main mark-submitted --job-id FULL_JOB_ID
```

Update later recruitment status with the application ID shown by `list`:

```bash
python -m src.main status --id APPLICATION_ID --status interview
```

Statuses: prepared, submitted, interview, offer, rejected, withdrawn. Discovery rows also distinguish filtered, review, preparing, submitting, uncertain and failed. The score measures recognized keyword overlap, not probability of getting hired. The source must be truthful; the verifier cannot independently validate real-world employment or qualifications. Personal/academic/independent activity is not counted as professional employment.

### Tailor from a specific job description

Save a job description privately (for example, `private_jobs/jd.txt`) and run:

```bash
python -m src.main apply --jd private_jobs/jd.txt --company "Employer" --role "Python Backend Developer" --compact
python -m src.main assess --jd private_jobs/jd.txt --role "Python Backend Developer"
python -m src.main profiles
python -m src.main assess --profile quant-dev
```

The role profile guides relevance ranking, but job descriptions never provide evidence about the applicant. `--compact` exports up to 3 ranked projects and 15 ranked skills; full evidence is retained in the audit. Override with `--max-projects` or `--max-skills`. Use `--require-pdf` to fail rather than log without a PDF. Batch preparation uses a private JSON manifest like `data/sample_jobs.json`.

### Optional model provider

Copy `.env.example` to `.env` only if you need optional credentials. Set `LLM_BASE_URL`, `LLM_MODEL`, and `LLM_API_KEY`, then add `--mode llm`. The OpenAI-compatible HTTP client uses `/chat/completions` over HTTPS or local loopback HTTP. The model sees only the constrained selection context and source bullets/skills. Source text may contain private details, so keep offline mode if those must remain local. Invalid output or provider failures fall back safely to deterministic verified tailoring. Provider charges may apply.

## Optional authorized submissions

**Default: no automatic submissions.** Public listing APIs do not generally grant an applicant permission to submit. Hosted application forms remain manual tasks. Both `--submit` and an individually configured authorized channel are required.

Edit the ignored `data/private/autopilot.local.json`. Credential examples are fictional; never copy personal credentials to Git. For example, add the following arrays to the existing preference object:

```json
{
  "greenhouse_authorizations": [
    {
      "board": "authorized-employer-board",
      "company": "Authorized Employer",
      "api_key_env": "GREENHOUSE_AUTHORIZED_EMPLOYER_API_KEY",
      "first_name": "Confirmed first name",
      "last_name": "Confirmed last name"
    }
  ],
  "email_authorizations": [
    {
      "company": "Employer Who Accepts Email Applications",
      "address": "careers@example.invalid"
    }
  ]
}
```

* **Greenhouse:** only an employer-issued, explicitly authorized Job Board API key may be used. Store it in `.env` under the exact named variable. Required custom fields, demographic questions, location questions or consent choices require review. Only verified contact fields and resume PDF can be sent.
* **Email:** only a published instruction to send a resume/application to the exact, allowlisted employer email address is accepted. Configure `JOB_SMTP_HOST`, `JOB_SMTP_PORT` (465 or 587), `JOB_SMTP_USER` (your confirmed master email) and `JOB_SMTP_PASSWORD` with your authorized provider credential. SMTP acceptance is recorded as sent, not as employer receipt.
* **Guardrails:** 20 attempts per configured local calendar day maximum, with lower user limits supported. A durable database claim happens before network transmission. Changed job/master data, tampered artifacts, existing duplicate applications and missing authorization block submission. Unconfirmed sends are marked uncertain and never blindly retried. Verify actual receipt before manual confirmation.

```bash
python -m src.main autopilot --submit
python -m src.main autopilot --submit --watch
```

The local process only runs while the computer is awake. Stop `--watch` with Ctrl+C. The optional macOS LaunchAgent installs an hourly background prepare-only run:

```bash
bash scripts/install_autopilot_macos.sh
# Only after authorizing eligible channels:
bash scripts/install_autopilot_macos.sh --submit
bash scripts/uninstall_autopilot_macos.sh
```

On Windows/Linux use the foreground `--watch` command or your own OS scheduler. This does not run in GitHub Actions or automatically on GitHub. The CI workflow uses only fictional fixtures; it cannot access your local resume or submit on your behalf.

## Unattended operation checklist

### Required for your own setup

- [ ] Enter and verify your real master resume; configure roles, locations, employment types, match threshold and daily application limit.
- [ ] Test a discovery pass and inspect a generated resume and the review queue.
- [ ] Add employer-authorized submission credentials and allowlists (Greenhouse, Lever or explicitly accepted email applications). Jobs with unsupported forms or missing authorization remain in manual review.
- [ ] Configure read-only IMAP credentials and approved sender mappings if you want email-based status suggestions.
- [ ] Start continuous operation with `python -m src.main autopilot --submit --watch` after authorization, or use the macOS scheduler documented above. Keep the computer awake, or deploy privately to an always-on machine. For discovery without submissions, omit `--submit`.
- [ ] Back up your local tracker, resume and settings securely; check the queue and email suggestions periodically.

### Remaining improvements for more hands-off operation

1. Automatically schedule inbox sync and send local notifications for interviews, offers, review items and failed/uncertain submissions.
2. Add a persistent, cross-platform background service with start/stop controls, health monitoring and restart recovery.
3. Add more employer-approved application integrations and extend geographic discovery coverage.
4. Add a guided dashboard onboarding form and optional PDF/DOCX resume import with mandatory fact review.

The existing version is usable now for local discovery, resume tailoring and tracking. Unattended submission is available only for explicitly authorized and supported channels. The agent cannot guarantee fully automatic applications to every job board, and should never bypass access restrictions, invent qualifications, or answer unknown screening questions.

## Files and validation

| Path | Purpose |
|---|---|
| `src/` | Discovery, screening, schemas, tailoring, verifier, renderer, tracker, CLI |
| `config/` | Generic search preference and employer-feed examples |
| `data/` | Fictional resume and job fixtures; ignored private files when configured |
| `scripts/` | Cross-platform installation and optional macOS scheduling |
| `templates/` | Resume rendering template |
| `tests/` | Offline regression tests with fictional data |
| `output/` | Local-only exports and application tracker |

Run the test suite after installation:

```bash
python -m unittest discover -s tests -v
```

The renderer uses ReportLab for text-based PDF output and has Markdown/HTML fallback. For scripts beyond default font coverage, configure `RESUME_FONT_REGULAR` and `RESUME_FONT_BOLD` with appropriate TrueType font files and inspect the generated PDF. Do not send the private audit to employers. Maintain the same database across runs to deduplicate; back it up only while the agent is stopped.

Official supported API documentation:
* [Greenhouse Job Board API](https://docs.greenhouse.io/job-board)
* [Lever postings API](https://github.com/lever/postings-api)
* [Ashby public job posting API](https://developers.ashbyhq.com/docs/public-job-posting-api)

## License

MIT. See [LICENSE](LICENSE). External employer APIs and services remain subject to their own terms. Use only data and submission credentials you are authorized to access.
