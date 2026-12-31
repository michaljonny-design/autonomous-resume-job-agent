"""Explicitly authorized submission channels. No browser automation or guessed answers."""
from __future__ import annotations

import base64
import json
import os
import re
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlencode

from .discovery import Job, Settings, Source, EMAIL, plain, request_json, fetch_jobs, BOARD
from .schemas import MasterResume


class ReviewRequired(RuntimeError):
    """No external submission has been attempted."""


@dataclass
class Submission:
    channel: str
    send: object


def multipart(values, pdf, file_field="resume"):
    boundary = "----jobagent" + uuid4().hex
    parts = []
    for key, value in values.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode())
    parts.extend([f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"resume.pdf\"\r\nContent-Type: application/pdf\r\n\r\n".encode(), pdf, f"\r\n--{boundary}--\r\n".encode()])
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def greenhouse_form(job, master, auth, get):
    if not re.fullmatch(r"\d+", job.external_id):
        raise ReviewRequired("Unexpected Greenhouse job identifier")
    if " ".join((auth.first_name + " " + auth.last_name).split()).casefold() != master.contact.name.casefold():
        raise ReviewRequired("Confirmed name fields must match master resume")
    endpoint = f"https://boards-api.greenhouse.io/v1/boards/{job.board}/jobs/{job.external_id}"
    details = get(endpoint + "?questions=true")
    if not isinstance(details,dict) or str(details.get("id")) != job.external_id or details.get("title") != job.title or plain(details.get("content")) != job.description:
        raise ReviewRequired("Employer posting changed or cannot be verified")
    if any(details.get(k) for k in ("location_questions","compliance","demographic_questions","data_compliance","ai_opt_out_request_url")):
        raise ReviewRequired("Employer form includes location, compliance, demographic, privacy or AI consent choices")
    questions = details.get("questions")
    if not isinstance(questions,list) or not questions:
        raise ReviewRequired("Application form schema unavailable")
    values = {"first_name":auth.first_name,"last_name":auth.last_name,"email":master.contact.email}
    if master.contact.phone:
        values["phone"] = master.contact.phone
    if not EMAIL.fullmatch(master.contact.email):
        raise ReviewRequired("Master email not valid")
    known = dict(first_name="input_text",last_name="input_text",email="input_text",phone="input_text",resume="input_file")
    present = set()
    for q in questions:
        if not isinstance(q,dict) or type(q.get("required")) is not bool or not isinstance(q.get("fields"),list) or not q["fields"]:
            raise ReviewRequired("Unrecognized application question schema")
        matched = set()
        for fld in q["fields"]:
            if isinstance(fld,dict) and known.get(fld.get("name")) == fld.get("type") and (fld.get("name") in values or fld.get("name") == "resume"):
                matched.add(fld["name"])
        if q["required"] and not matched:
            raise ReviewRequired("An application question requires a user-provided answer")
        present |= matched
    if not {"first_name","last_name","email","resume"} <= present:
        raise ReviewRequired("Standard contact and resume fields are not all published")
    return endpoint, {k:v for k,v in values.items() if k in present}


def email_explicit(job, address):
    # Exact, intentionally approved address must be part of a positive email-application instruction.
    for line in job.description.splitlines():
        if address.casefold() in line.casefold() and re.search(r"\b(?:apply|application|resume|cv|résumé)\b",line,re.I) and re.search(r"\b(?:email|e-mail|send|submit|forward|mail)\b",line,re.I):
            if not re.search(r"\b(?:do not|don't|never|no resumes?|no applications?|not accept|agency|agencies|accommodation|accessibility|questions)\b",line,re.I):
                found = re.findall(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", line)
                if address.casefold() in {x.casefold() for x in found}:
                    return True
    return False


def prepare_submission(job: Job, master: MasterResume, settings: Settings, pdf: Path, get=request_json):
    """Preflight only. Returns a callable that sends exactly once after a durable claim."""
    data = pdf.read_bytes()
    if not data.startswith(b"%PDF-") or len(data) > 8_000_000:
        raise ReviewRequired("Missing/invalid or oversized resume PDF")
    # Default empty allowlists prevent all external sends.
    for auth in settings.greenhouse_authorizations:
        if job.provider == "greenhouse" and auth.board == job.board and auth.company == job.company:
            key = os.environ.get(auth.api_key_env)
            if not key:
                raise ReviewRequired("Employer-authorized Greenhouse API key not configured")
            try:
                endpoint, values = greenhouse_form(job, master, auth, get)
            except ReviewRequired:
                raise
            except Exception as exc:
                raise ReviewRequired("Could not validate live Greenhouse form: " + type(exc).__name__) from None
            body, content_type = multipart(values, data)
            token = base64.b64encode((key + ":").encode()).decode()
            def send():
                result = get(endpoint,data=body,headers={"Authorization":"Basic "+token,"Content-Type":content_type})
                if isinstance(result,dict) and result.get("success") is True:
                    return "Greenhouse explicitly acknowledged application"
                raise RuntimeError("Employer response did not explicitly confirm submission")
            return Submission("greenhouse",send)
    for auth in settings.lever_authorizations:
        if job.provider != "lever" or (auth.board,auth.company,auth.external_id)!=(job.board,job.company,job.external_id):
            continue
        if not BOARD.fullmatch(job.board) or not BOARD.fullmatch(job.external_id) or auth.job_fingerprint!=job.fingerprint:
            raise ReviewRequired("Lever authorization does not match current posting fingerprint")
        key=os.environ.get(auth.api_key_env)
        if not key:
            raise ReviewRequired("Employer-authorized Lever API key not configured")
        endpoint=f"https://api.lever.co/v0/postings/{job.board}/{job.external_id}"
        try:
            fresh=get(endpoint+"?mode=json")
            source=Source(provider="lever",board=job.board,company=job.company,domain=job.domain)
            normalized,_=fetch_jobs(source,get=lambda _: [fresh])
        except Exception:
            raise ReviewRequired("Unable to confirm live Lever posting") from None
        if len(normalized)!=1 or normalized[0].fingerprint!=job.fingerprint:
            raise ReviewRequired("Lever posting changed; obtain renewed employer approval")
        if not EMAIL.fullmatch(master.contact.email):
            raise ReviewRequired("Master email not valid")
        # Lever does not expose custom questions through this API. The authorization
        # must be explicit for this exact posting and confirm the employer requires
        # only basic contact/resume fields, with no custom, consent or privacy answers.
        values={"name":master.contact.name,"email":master.contact.email}
        if master.contact.phone:
            values["phone"]=master.contact.phone
        body,content_type=multipart(values,data)
        def send():
            import time
            time.sleep(0.6)
            result=get(endpoint+"?"+urlencode({"key":key}),data=body,headers={"Content-Type":content_type})
            if isinstance(result,dict) and result.get("ok") is True and result.get("applicationId"):
                return "Lever acknowledged application"
            raise RuntimeError("Lever did not confirm application")
        return Submission("lever",send)
    for auth in settings.ashby_authorizations:
        if job.provider != "ashby" or (auth.board,auth.company,auth.external_id)!=(job.board,job.company,job.external_id):
            continue
        try:
            from uuid import UUID
            UUID(job.external_id)
        except ValueError:
            raise ReviewRequired("Ashby posting has no verified UUID") from None
        key=os.environ.get(auth.api_key_env)
        if not key or auth.job_fingerprint!=job.fingerprint:
            raise ReviewRequired("Missing authorized Ashby credential or changed fingerprint")
        token=base64.b64encode((key+":").encode()).decode()
        headers={"Authorization":"Basic "+token,"Content-Type":"application/json"}
        try:
            fresh,_=fetch_jobs(Source(provider="ashby",board=job.board,company=job.company,domain=job.domain),get=get)
            if not any(item.fingerprint==job.fingerprint for item in fresh):
                raise ValueError("Posting changed")
            result=get("https://api.ashbyhq.com/jobPosting.info",
                       data=json.dumps({"jobPostingId":job.external_id,"includeUnpublishedJobPostings":False}).encode(),headers=headers)
            details=result["results"]
            if result.get("success") is not True or details.get("id")!=job.external_id or details.get("title")!=job.title:
                raise ValueError("Different posting")
            if details.get("surveyFormDefinitions") != []:
                raise ValueError("Survey choices not explicitly absent")
            fields=details["applicationFormDefinition"]["fields"]
            known={"_systemfield_name":"String","_systemfield_email":"Email","_systemfield_resume":"File"}
            if len(fields)!=3 or {f["field"]["path"]:f["field"]["type"] for f in fields}!=known:
                raise ValueError("Custom or ambiguous application form")
            if not EMAIL.fullmatch(master.contact.email):
                raise ValueError("Invalid email")
        except Exception:
            raise ReviewRequired("Ashby live form, posting or basic-only authorization could not be verified") from None
        payload={"fieldSubmissions":[{"path":"_systemfield_name","value":master.contact.name},
                    {"path":"_systemfield_email","value":master.contact.email},
                    {"path":"_systemfield_resume","value":"resume_1"}]}
        body,ctype=multipart({"jobPostingId":job.external_id,"applicationForm":json.dumps(payload),
                             "allowSubmissionForUnpublishedJobPosting":"false"},data,"resume_1")
        def send():
            result=get("https://api.ashbyhq.com/applicationForm.submit",data=body,
                       headers={"Authorization":"Basic "+token,"Content-Type":ctype})
            details=result.get("results",{}) if isinstance(result,dict) else {}
            if result.get("success") is True and not result.get("blocked") and not details.get("blocked") and details.get("submittedFormInstance"):
                return "Ashby acknowledged application"
            raise RuntimeError("Ashby did not confirm application")
        return Submission("ashby",send)
    if job.provider in ("remotive","arbeitnow"):
        raise ReviewRequired("Aggregated listing: use the attributed application link and verify employer directly")
    for auth in settings.email_authorizations:
        if auth.company != job.company or not email_explicit(job,auth.address):
            continue
        host,user,password = (os.environ.get(k) for k in ("JOB_SMTP_HOST","JOB_SMTP_USER","JOB_SMTP_PASSWORD"))
        if not host or not user or not password or user.casefold() != master.contact.email.casefold():
            raise ReviewRequired("SMTP credentials must belong to the confirmed master email")
        if not re.fullmatch(r"[A-Za-z0-9.-]+",host) or not EMAIL.fullmatch(user):
            raise ReviewRequired("Invalid SMTP configuration")
        port = int(os.environ.get("JOB_SMTP_PORT","465"))
        if port not in (465,587):
            raise ReviewRequired("SMTP must use TLS port 465 or 587")
        msg = EmailMessage()
        msg["From"],msg["To"] = user,auth.address
        msg["Subject"] = f"Application — {job.title}"
        msg.set_content(f"Dear Hiring Team,\n\nI would like to apply for the {job.title} position at {job.company}. Please find my tailored resume attached for your consideration.\n\nThank you,\n{master.contact.name}\n")
        msg.add_attachment(data,maintype="application",subtype="pdf",filename="resume.pdf")
        def send():
            context = ssl.create_default_context()
            client = smtplib.SMTP_SSL(host,port,timeout=30,context=context) if port == 465 else smtplib.SMTP(host,port,timeout=30)
            with client as smtp:
                if port == 587:
                    smtp.starttls(context=context)
                smtp.login(user,password)
                refused = smtp.send_message(msg,from_addr=user,to_addrs=[auth.address])
                if refused:
                    raise RuntimeError("SMTP rejected recipient")
            return "SMTP server accepted application email; employer receipt not yet confirmed"
        return Submission("email",send)
    raise ReviewRequired("Hosted application or no explicitly authorized application channel; submit manually")
