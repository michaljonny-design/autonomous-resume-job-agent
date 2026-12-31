"""Public employer job-board adapters; no scraping, cookies, or applicant login."""
from __future__ import annotations

import hashlib
import html
import json
import re
import time
import os
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from typing import Literal

from pydantic import Field, field_validator, model_validator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from .schemas import StrictModel, Line

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCES = ROOT / "config/job_sources.json"
DEFAULT_CONFIG = ROOT / "config/autopilot.example.json"
LOCAL_CONFIG = ROOT / "data/private/autopilot.local.json"
BOARD = re.compile(r"^[a-zA-Z0-9_-]{1,100}$")
EMAIL = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


class Source(StrictModel):
    provider: Literal["greenhouse", "lever", "ashby", "remotive", "arbeitnow"]
    board: Line
    company: Line
    domain: Literal["technology", "fintech", "quant"] = "technology"

    @field_validator("board")
    @classmethod
    def board_safe(cls, value):
        if not BOARD.fullmatch(value):
            raise ValueError("Invalid employer board token")
        return value


class GreenhouseAuthorization(StrictModel):
    board: Line
    company: Line
    api_key_env: Line
    first_name: Line
    last_name: Line

    @field_validator("api_key_env")
    @classmethod
    def env_safe(cls, value):
        if not re.fullmatch(r"GREENHOUSE_[A-Z0-9_]+_API_KEY", value):
            raise ValueError("Use a dedicated GREENHOUSE_*_API_KEY env variable")
        return value


class LeverAuthorization(StrictModel):
    board: Line
    company: Line
    external_id: Line
    job_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    api_key_env: Line
    confirmed_basic_form: Literal[True]

    @field_validator("api_key_env")
    @classmethod
    def env_safe(cls, value):
        if not re.fullmatch(r"LEVER_[A-Z0-9_]+_API_KEY",value):
            raise ValueError("Use a dedicated LEVER_*_API_KEY variable")
        return value


class AshbyAuthorization(StrictModel):
    board: Line
    company: Line
    external_id: Line
    job_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    api_key_env: Line
    confirmed_basic_form: Literal[True]

    @field_validator("api_key_env")
    @classmethod
    def env_safe(cls,value):
        if not re.fullmatch(r"ASHBY_[A-Z0-9_]+_API_KEY",value):
            raise ValueError("Use a dedicated ASHBY_*_API_KEY variable")
        return value


class EmailAuthorization(StrictModel):
    company: Line
    address: Line

    @field_validator("address")
    @classmethod
    def email_safe(cls, value):
        if not EMAIL.fullmatch(value):
            raise ValueError("Invalid application email")
        return value


class EmailStatusSender(StrictModel):
    company: Line
    address: Line

    @field_validator("address")
    @classmethod
    def email_safe(cls,value):
        if not EMAIL.fullmatch(value):
            raise ValueError("Invalid email status sender")
        return value


class Settings(StrictModel):
    locations: list[Line] = Field(default_factory=lambda: ["Remote"], min_length=1, max_length=30)
    remote_regions: list[Line] = Field(default_factory=list, max_length=30)
    roles: list[Literal["python", "fintech", "quant-dev", "quant-research", "execution", "market-maker", "quant-trader"]] = Field(default_factory=list)
    custom_titles: list[Line] = Field(default_factory=list, max_length=30)
    target_level: Literal["entry-level", "any"] = "entry-level"
    max_required_experience_years: int = Field(default=1, ge=0, le=30)
    employment_types: list[Literal["full-time", "internship", "part-time", "contract"]] = Field(default_factory=lambda: ["full-time", "internship"], min_length=1)
    timezone: Line = "UTC"
    min_match: int = Field(default=55, ge=0, le=100)
    min_required_match: int = Field(default=65, ge=0, le=100)
    daily_submission_limit: int = Field(default=20, ge=1, le=20)
    max_preparations_per_run: int = Field(default=30, ge=1, le=100)
    interval_minutes: int = Field(default=60, ge=15, le=1440)
    greenhouse_authorizations: list[GreenhouseAuthorization] = Field(default_factory=list)
    lever_authorizations: list[LeverAuthorization] = Field(default_factory=list)
    ashby_authorizations: list[AshbyAuthorization] = Field(default_factory=list)
    email_authorizations: list[EmailAuthorization] = Field(default_factory=list)
    email_status_senders: list[EmailStatusSender] = Field(default_factory=list,max_length=100)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Use a valid IANA timezone such as UTC or Europe/London") from None
        return value

    @model_validator(mode="after")
    def at_least_one_target(self):
        if not self.roles and not self.custom_titles:
            raise ValueError("Select at least one role profile or custom job title")
        return self


class Job(StrictModel):
    provider: Literal["greenhouse", "lever", "ashby", "remotive", "arbeitnow"]
    board: Line
    external_id: Line
    company: Line
    title: Line
    location: str
    employment: str = ""
    workplace: str = ""
    description: str = Field(min_length=1, max_length=250000)
    apply_url: Line
    domain: Literal["technology", "fintech", "quant"] = "technology"

    @property
    def key(self):
        return hashlib.sha256(f"{self.provider}:{self.board}:{self.external_id}".encode()).hexdigest()

    @property
    def canonical_url(self):
        u = urlsplit(self.apply_url)
        # Tracking parameters do not create a second opening; preserve job ID in query if needed.
        identity_params = {"gh_jid", "job_id", "jobid", "id", "postingid", "posting_id", "req_id", "requisitionid"}
        query = urlencode(sorted((k,v) for k,v in parse_qsl(u.query,keep_blank_values=True) if k.casefold() in identity_params))
        return urlunsplit((u.scheme, u.netloc.lower(), u.path.rstrip("/"), query, ""))

    @property
    def fingerprint(self):
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        if tag in {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "tr"}:
            self.parts.append("\n")
        if tag == "a":
            href = dict(attrs).get("href", "")
            if href.startswith("mailto:"):
                self.parts.append(" " + href[7:].split("?")[0] + " ")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        if tag in {"p", "div", "li", "tr"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain(value):
    parser = _Text()
    parser.feed(html.unescape(str(value or "")))
    return re.sub(r"\n\s*\n+", "\n", "".join(parser.parts)).strip()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request_json(url, *, data=None, headers=None):
    """Fixed API endpoints only; no redirects (especially with credentials)."""
    u = urlsplit(url)
    if u.scheme != "https" or u.netloc not in {"boards-api.greenhouse.io", "api.lever.co", "api.ashbyhq.com", "remotive.com", "www.arbeitnow.com"}:
        raise ValueError("Unapproved API host")
    req = urllib.request.Request(url, data=data, headers={"User-Agent":"ResumeJobAgent/2.0", "Accept":"application/json", **(headers or {})})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=25) as response:
        payload = response.read(25_000_001)
        if len(payload) > 25_000_000:
            raise ValueError("Response exceeded size limit")
        return json.loads(payload)


def load_sources(path=DEFAULT_SOURCES):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not raw or len(raw) > 100:
        raise ValueError("Sources must be a list of 1–100 employer boards")
    sources = [Source.model_validate(entry) for entry in raw]
    if len({(s.provider,s.board) for s in sources}) != len(sources):
        raise ValueError("Duplicate employer board")
    return sources


def load_settings(path=None):
    selected = Path(path) if path else LOCAL_CONFIG if LOCAL_CONFIG.exists() else DEFAULT_CONFIG
    raw = json.loads(selected.read_text(encoding="utf-8"))
    # Preserve the original Pune/remote configuration created by older versions.
    if isinstance(raw,dict) and "remote_regions" not in raw and any(str(v).casefold()=="pune" for v in raw.get("locations",[])):
        raw["remote_regions"] = ["India"]
        raw.setdefault("timezone","Asia/Kolkata")
    return Settings.model_validate(raw)


def remotive_cached(get):
    """Persist a six-hour cache including failed attempts to honor feed guidance."""
    cache=ROOT / "data/private/remotive_cache.json"
    try:
        old=json.loads(cache.read_text(encoding="utf-8"))
        if time.time()-old["attempt"] < 21600:
            if "payload" in old:
                return old["payload"]
            raise RuntimeError("Remotive cooldown after failed request")
    except (OSError,ValueError,KeyError,TypeError):
        pass
    cache.parent.mkdir(parents=True,exist_ok=True)
    def save(record):
        tmp=cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(record),encoding="utf-8")
        os.replace(tmp,cache)
    stamp=time.time()
    save({"attempt":stamp})
    data=get("https://remotive.com/api/remote-jobs")
    save({"attempt":stamp,"payload":data})
    return data


def fetch_jobs(source: Source, get=request_json):
    b = source.board
    if source.provider == "greenhouse":
        rows = get(f"https://boards-api.greenhouse.io/v1/boards/{b}/jobs?content=true")["jobs"]
    elif source.provider == "lever":
        rows = get(f"https://api.lever.co/v0/postings/{b}?mode=json")
    elif source.provider == "ashby":
        rows = get(f"https://api.ashbyhq.com/posting-api/job-board/{b}")["jobs"]
    elif source.provider == "remotive":
        rows = (remotive_cached(get) if get is request_json else get("https://remotive.com/api/remote-jobs"))["jobs"]
    else:
        rows = get("https://www.arbeitnow.com/api/job-board-api")["data"]
    if not isinstance(rows, list):
        raise ValueError("Unexpected employer feed response")
    jobs, skipped = [], 0
    for row in rows:
        try:
            if source.provider == "greenhouse":
                data = dict(external_id=str(row["id"]), title=row["title"], location=(row.get("location") or {}).get("name", ""),
                            description=plain(row.get("content")), apply_url=row["absolute_url"])
            elif source.provider == "lever":
                cat = row.get("categories") or {}
                sections = [row.get("descriptionPlain") or plain(row.get("description")), *[
                    str(item.get("text", "")) + "\n" + plain(item.get("content")) for item in row.get("lists", [])],
                    row.get("additionalPlain") or plain(row.get("additional"))]
                data = dict(external_id=str(row["id"]), title=row["text"], location=cat.get("location") or "",
                            employment=cat.get("commitment") or "", workplace=row.get("workplaceType") or "",
                            description="\n".join(sections).strip(), apply_url=row.get("applyUrl") or row["hostedUrl"])
            elif source.provider == "ashby":
                if row.get("isListed") is False:
                    continue
                url = row.get("applyUrl") or row["jobUrl"]
                data = dict(external_id=str(row.get("id") or url), title=row["title"], location=row.get("location") or "",
                            employment=row.get("employmentType") or "", workplace=row.get("workplaceType") or ("Remote" if row.get("isRemote") else ""),
                            description=row.get("descriptionPlain") or plain(row.get("descriptionHtml")), apply_url=url)
            elif source.provider == "remotive":
                data = dict(external_id=str(row["id"]),title=row["title"],location=row.get("candidate_required_location") or "Remote",
                            workplace="Remote",employment=(row.get("job_type") or "").replace("_","-"),
                            description=plain(row.get("description")),apply_url=row["url"])
            else:
                data = dict(external_id=row["slug"],title=row["title"],location=row.get("location") or "",
                            workplace="Remote" if row.get("remote") is True else "",
                            employment=" ".join(row.get("job_types") or []),description=plain(row.get("description")),apply_url=row["url"])
            u = urlsplit(data["apply_url"])
            if u.scheme != "https" or not u.hostname or u.username or u.password:
                raise ValueError("Invalid application URL")
            if source.provider in ("remotive","arbeitnow") and u.hostname not in ("remotive.com","www.remotive.com","www.arbeitnow.com","arbeitnow.com"):
                raise ValueError("Aggregator attribution link missing")
            jobs.append(Job(provider=source.provider, board=b, company=row["company_name"] if source.provider in ("remotive","arbeitnow") else source.company, domain=source.domain, **data))
        except (KeyError, TypeError, ValueError, AttributeError):
            skipped += 1
    return jobs, skipped
