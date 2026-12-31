"""Extract document text for a human-verified draft, never invent qualifications."""
import io
import re
import zipfile
from pathlib import Path
from .schemas import MasterResume

LIMIT=2_000_000

def extract_text(filename, contents):
    if len(contents)>LIMIT:
        raise ValueError("Resume file exceeds 2 MB")
    ext=Path(filename).suffix.lower()
    if ext==".pdf":
        from pypdf import PdfReader
        reader=PdfReader(io.BytesIO(contents))
        if reader.is_encrypted or len(reader.pages)>20:
            raise ValueError("Use an unlocked PDF up to 20 pages")
        text="\n".join(page.extract_text() or "" for page in reader.pages)
    elif ext==".docx":
        from docx import Document
        with zipfile.ZipFile(io.BytesIO(contents)) as archive:
            if sum(i.file_size for i in archive.infolist())>20_000_000 or len(archive.infolist())>200:
                raise ValueError("Document too large")
        doc=Document(io.BytesIO(contents))
        text="\n".join([p.text for p in doc.paragraphs]+[c.text for t in doc.tables for r in t.rows for c in r.cells])
    else:
        raise ValueError("Choose PDF or DOCX")
    text=text.strip()
    if not text or len(text)>60_000:
        raise ValueError("Unreadable, scanned or too long; provide text manually")
    return text

def candidate_fields(text):
    lines=[line.strip() for line in text.splitlines() if line.strip()]
    email=re.search(r"[A-Za-z0-9.+_%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",text)
    # Only literal skills under explicit skills headings, not inferred from projects.
    skills=[]
    active=False
    for line in lines:
        if re.match(r"^(?:technical |core )?skills\s*:?",line,re.I):
            active=True
            line=re.sub(r"^(?:technical |core )?skills\s*:?\s*","",line,flags=re.I)
        elif re.match(r"^(?:education|experience|projects|certifications|summary|achievements|interests|languages|work history)\b",line,re.I):
            active=False
        if active and line:
            skills.extend(x.strip(" •-") for x in re.split(r"[,;|•]",line) if x.strip(" •-"))
    return {"name":lines[0] if lines else "", "email":email.group() if email else "",
            "skills":"\n".join(dict.fromkeys(skills[:100]))}

def wizard_master(form):
    import json
    def lines(key): return [v.strip() for v in form.get(key,"").splitlines() if v.strip()]
    contact={"name":form.get("name","").strip(),"email":form.get("email","").strip(),
             "location":form.get("location","").strip() or None,"phone":form.get("phone","").strip() or None}
    data={"contact":contact,"skills":lines("skills"),"summary":form.get("summary","").strip() or None}
    if form.get("education_degree","").strip() or form.get("education_school","").strip():
        data["education"]=[{"degree":form.get("education_degree","").strip(),"institution":form.get("education_school","").strip()}]
    if form.get("project_name","").strip() or lines("project_bullets"):
        data["projects"]=[{"id":"project-1","name":form.get("project_name","").strip(),
            "technologies":lines("project_technologies"),
            "bullets":[{"id":f"project-bullet-{i+1}","text":v} for i,v in enumerate(lines("project_bullets"))]}]
    if form.get("experience_title","").strip() or lines("experience_bullets"):
        data["experience"]=[{"id":"experience-1","title":form.get("experience_title","").strip(),
            "company":form.get("experience_company","").strip(),
            "bullets":[{"id":f"experience-bullet-{i+1}","text":v} for i,v in enumerate(lines("experience_bullets"))]}]
    # Enter exact source facts; no model guesses, IDs generated only for structure.
    for key in ("education","projects","experience","certifications","skill_notes"):
        if form.get(key,"").strip():
            data[key]=json.loads(form[key])
    return MasterResume.model_validate(data)
