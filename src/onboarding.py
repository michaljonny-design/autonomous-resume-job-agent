"""Guided, local-only onboarding with explicit source facts and no invented data."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

from .discovery import EMAIL, Settings, load_settings
from .profiles import PROFILES
from .schemas import MasterResume
from pydantic import ValidationError

Reader = Callable[[str], str]


def ask(read: Reader, message: str, default: str | None = None, required: bool = False):
    while True:
        value = read(message + (f" [{default}]" if default is not None else "") + ": ").strip()
        if not value and default is not None:
            value = default
        if value or not required:
            return value
        print("Please enter a value.")


def items(text: str):
    """Comma-separated short labels, preserving user-confirmed spelling."""
    values = []
    seen = set()
    for s in text.split(","):
        s = s.strip()
        if s and s.casefold() not in seen:
            values.append(s)
            seen.add(s.casefold())
    return values


def number(read, message, default, lower, upper):
    while True:
        try:
            v = int(ask(read,message,str(default)))
            if lower <= v <= upper:
                return v
        except ValueError:
            pass
        print(f"Enter an integer from {lower} to {upper}.")


def yes(read, message, default="n"):
    while True:
        value = ask(read,message+" (y/n)",default).casefold()
        if value in ("y","yes"):
            return True
        if value in ("n","no"):
            return False
        print("Enter y or n.")


def bullets(read, prefix):
    values=[]
    print("Enter exact, truthful accomplishment bullets, one per prompt. Blank finishes.")
    while True:
        text=ask(read,f"Bullet {len(values)+1}",required=not values)
        if not text:
            return values
        values.append({"id":f"{prefix}-b{len(values)+1}","text":text})


def collect_master(read: Reader = input):
    print("\nCreate your private master resume. Enter only facts you can substantiate; leave unknown optional fields blank.\n")
    name=ask(read,"Full name",required=True)
    while True:
        email=ask(read,"Email",required=True)
        if EMAIL.fullmatch(email):
            break
        print("Enter a valid email address.")
    location=ask(read,"Location (city, country; optional)")
    phone=ask(read,"Phone (optional)")
    links=items(ask(read,"Portfolio/profile links, comma separated (optional)"))
    summary=ask(read,"Existing truthful summary (optional)")
    skills=[]
    notes={}
    print("Enter one skill at a time. Use 'skill | scope or proficiency' if relevant, e.g. SQL | coursework. Blank finishes.")
    while True:
        value=ask(read,"Skill",required=not skills)
        if not value:
            break
        name_part, _, note = value.partition("|")
        skill=name_part.strip()
        if not skill or any(s.casefold()==skill.casefold() for s in skills):
            print("Enter a unique skill name.")
            continue
        skills.append(skill)
        if note.strip():
            notes[skill]=note.strip()
    education=[]
    while yes(read,"Add an education entry?"):
        education.append({"degree":ask(read,"Degree/program",required=True),"institution":ask(read,"Institution",required=True),
                          "dates":ask(read,"Dates or expected graduation (optional)") or None,
                          "details":items(ask(read,"Honors or details, comma separated (optional)"))})
    projects=[]
    while yes(read,"Add a project?"):
        pid=f"project-{len(projects)+1}"
        projects.append({"id":pid,"name":ask(read,"Project name",required=True),"role":ask(read,"Your actual role/contribution (optional)") or None,
                         "dates":ask(read,"Dates (optional)") or None,"technologies":items(ask(read,"Technologies actually used, comma separated (optional)")),
                         "bullets":bullets(read,pid)})
    experience=[]
    while yes(read,"Add work or independent experience?"):
        eid=f"experience-{len(experience)+1}"
        experience.append({"id":eid,"title":ask(read,"Actual job title or independent role",required=True),"company":ask(read,"Employer or Independent",required=True),
                           "dates":ask(read,"Dates (optional)") or None,"bullets":bullets(read,eid)})
    certifications=[]
    while yes(read,"Add a certification?"):
        certifications.append({"name":ask(read,"Certification name",required=True),"issuer":ask(read,"Issuer",required=True),
                               "dates":ask(read,"Dates (optional)") or None})
    return MasterResume.model_validate({"contact":{"name":name,"email":email,"location":location or None,"phone":phone or None,"links":links},
            "summary":summary or None,"skills":skills,"skill_notes":notes,"education":education,"projects":projects,
            "experience":experience,"certifications":certifications})


def collect_settings(read: Reader = input, existing: Settings | None = None):
    old=existing.model_dump(mode="json") if existing else {}
    print("\nJob search preferences. The agent will not infer location eligibility or qualifications.\n")
    while True:
        locations=items(ask(read,"Target cities/countries, plus Remote if desired",", ".join(old.get("locations",["Remote"])),required=True))
        if locations:
            break
    remote_regions=[]
    if any(x.casefold()=="remote" for x in locations):
        remote_regions=items(ask(read,"Countries/regions where you can actually work remotely (blank = queue unclear listings)",
                                 ", ".join(old.get("remote_regions",[]))))
    profiles=[k for k in PROFILES if k!="generic"]
    print("Built-in profiles: "+", ".join(profiles))
    while True:
        entered=ask(read,"Role profiles, comma separated; 'all' for all; 'none' for custom only",
                    ", ".join(old["roles"]) if old.get("roles") else "all" if existing is None else "none").casefold()
        roles=profiles if entered=="all" else [] if entered=="none" else items(entered)
        if set(roles)<=set(profiles):
            custom=items(ask(read,"Custom job title keywords, comma separated (optional)",", ".join(old.get("custom_titles",[]))))
            if roles or custom:
                break
        print("Choose valid profiles or at least one custom title.")
    while True:
        level=ask(read,"Target seniority (entry-level or any)",old.get("target_level","entry-level")).casefold()
        if level in ("entry-level","any"):
            break
    maximum=number(read,"Maximum stated years of required professional experience to include",old.get("max_required_experience_years",1),0,30)
    while True:
        employment=items(ask(read,"Employment types (full-time, internship, part-time, contract)",", ".join(old.get("employment_types",["full-time","internship"]))).casefold())
        if employment and set(employment)<={"full-time","internship","part-time","contract"}:
            break
        print("Choose at least one listed employment type.")
    while True:
        tz=ask(read,"IANA timezone for daily limit",old.get("timezone","UTC"))
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo(tz)
            break
        except (ZoneInfoNotFoundError, ValueError):
            print("Invalid timezone. Examples: UTC, Asia/Kolkata, Europe/London, America/New_York.")
    old.update(locations=locations,remote_regions=remote_regions,roles=roles,custom_titles=custom,target_level=level,
               max_required_experience_years=maximum,employment_types=employment,timezone=tz,
               min_match=number(read,"Minimum overall keyword match percentage",old.get("min_match",55),0,100),
               min_required_match=number(read,"Minimum required keyword match percentage",old.get("min_required_match",65),0,100),
               daily_submission_limit=number(read,"Daily authorized submission attempt ceiling",old.get("daily_submission_limit",20),1,20),
               interval_minutes=number(read,"Polling interval in minutes",old.get("interval_minutes",60),15,1440))
    return Settings.model_validate(old)


def write_private(path: Path, model, *, replace=False):
    """Create private file; never overwrite without an explicit confirmed update."""
    path.parent.mkdir(parents=True,exist_ok=True)
    flags=os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if replace else os.O_EXCL)
    fd=os.open(path,flags,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as file:
        file.write(model.model_dump_json(indent=2)+"\n")


def initialize(master_path: Path, config_path: Path, imported: Path | None = None, *, read: Reader = input):
    if imported is not None and master_path.exists():
        raise ValueError("Private master already exists; refusing to overwrite it. Edit it explicitly if you need to update it.")
    master=None
    if master_path.exists():
        print("Existing private master kept unchanged.")
    else:
        if imported:
            from .main import load_master
            master=load_master(imported)
            print("Structured resume imported and validated locally.")
        else:
            master=collect_master(read)
        print(f"Resume contains {len(master.skills)} skills, {len(master.projects)} projects and {len(master.experience)} experience entries.")
        if not yes(read,"I confirm all the supplied resume facts are truthful and approved for use"):
            print("Cancelled. No files were written.")
            return 1
    config=None
    if config_path.exists():
        print("Existing private preferences kept unchanged.")
    else:
        config=collect_settings(read)
    # Complete interactive validation before writes.
    if master is not None:
        write_private(master_path,master)
        print("Private master saved.")
    if config is not None:
        write_private(config_path,config)
        print("Private preferences saved. Submission authorizations remain empty.")
    print("Ready. Run 'python -m src.main autopilot' for a prepare-only discovery pass.")
    return 0


def configure(config_path: Path, *, read: Reader = input):
    old=load_settings(config_path) if config_path.is_file() else None
    settings=collect_settings(read,old)
    if not yes(read,"Save these private search preferences",default="y"):
        print("No changes saved.")
        return 1
    write_private(config_path,settings,replace=old is not None)
    print("Private preferences saved. Existing authorized channels were preserved, if any.")
    return 0
