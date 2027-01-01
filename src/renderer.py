"""Single-column ATS-friendly resume exports, gated by source verification."""
from __future__ import annotations

import html
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from .schemas import GapAnalysis, JobDescription, MasterResume, TailoredResume
from .tailor import assert_verified, display_skill

ROOT = Path(__file__).resolve().parents[1]


def _md(value: str) -> str:
    return re.sub(r"([\\\x60*_\[\]<>|])", r"\\\1", value)


def _contact_lines(resume: TailoredResume) -> list[str]:
    c = resume.contact
    return [x for x in [c.email, c.phone, c.location, *c.links] if x]


def _sections(resume: TailoredResume) -> list[tuple[str, list[tuple[str, str]]]]:
    """Common content model used for all formats; no IDs or gap data on resume."""
    sections: list[tuple[str, list[tuple[str, str]]]] = []
    if resume.summary:
        sections.append(("Summary", [("body", resume.summary)]))
    if resume.skills:
        sections.append(("Technical Skills", [("body", ", ".join(display_skill(s, resume.skill_notes) for s in resume.skills))]))
    if resume.experience:
        rows = []
        for group in resume.experience:
            rows.append(("subhead", f"{group.title} | {group.company}" + (f" | {group.dates}" if group.dates else "")))
            rows.extend(("bullet", b.text) for b in group.bullets)
        sections.append(("Experience", rows))
    if resume.projects:
        rows = []
        for group in resume.projects:
            rows.append(("subhead", group.name + (f" | {group.dates}" if group.dates else "")))
            if group.role:
                rows.append(("body", "Role: " + group.role))
            if group.technologies:
                rows.append(("body", "Technologies: " + ", ".join(group.technologies)))
            rows.extend(("bullet", b.text) for b in group.bullets)
        sections.append(("Projects", rows))
    if resume.education:
        rows = []
        for e in resume.education:
            rows.append(("subhead", e.degree))
            rows.append(("body", e.institution + (f" | {e.dates}" if e.dates else "")))
            rows.extend(("bullet", d) for d in e.details)
        sections.append(("Education", rows))
    if resume.certifications:
        rows = []
        for c in resume.certifications:
            rows.append(("subhead", c.name))
            rows.append(("body", " | ".join(x for x in [c.issuer, c.dates, c.location] if x)))
        sections.append(("Certifications", rows))
    if resume.strengths:
        sections.append(("Key Strengths", [("bullet", s) for s in resume.strengths]))
    return sections


def _md_section(title: str, rows: list[tuple[str, str]]) -> str:
    body = []
    for kind, value in rows:
        if kind == "subhead":
            body.append("\n### " + _md(value))
        elif kind == "bullet":
            body.append("- " + _md(value))
        else:
            body.append(_md(value))
    return "## " + title + "\n\n" + "\n".join(body).strip() + "\n\n"


def render_markdown(resume: TailoredResume) -> str:
    content = {name.lower().replace(" ", "_") + "_section": _md_section(name, rows) for name, rows in _sections(resume)}
    values = {
        "name": _md(resume.contact.name),
        "contact": " | ".join(_md(x) for x in _contact_lines(resume)),
        "summary_section": content.get("summary_section", ""),
        "skills_section": content.get("technical_skills_section", ""),
        "experience_section": content.get("experience_section", ""),
        "projects_section": content.get("projects_section", ""),
        "education_section": content.get("education_section", ""),
        "certifications_section": content.get("certifications_section", ""),
        "strengths_section": content.get("key_strengths_section", ""),
    }
    template = (ROOT / "templates" / "resume_template.md").read_text(encoding="utf-8")
    try:
        from jinja2 import Environment, StrictUndefined
    except ImportError:
        # The bundled template only uses simple variables; Markdown remains
        # available if Jinja2 is missing in a minimal environment.
        return re.sub(r"{{\s*([a-z_]+)\s*}}", lambda m: values[m.group(1)], template).strip() + "\n"
    # This trusted template produces Markdown, never HTML. Values are Markdown-escaped above.
    environment = Environment(autoescape=False, undefined=StrictUndefined)  # nosec B701
    return environment.from_string(template).render(**values).strip() + "\n"


def render_html(resume: TailoredResume) -> str:
    esc = html.escape
    parts = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<title>Resume - ' + esc(resume.contact.name) + '</title>',
        """<style>
        @page { size: A4; margin: 16mm; }
        body { font: 11pt/1.45 Arial, sans-serif; color: #17212a; max-width: 770px; margin: 30px auto; padding: 0 18px; }
        h1 { font-size: 23pt; margin: 0 0 4px; }
        h2 { font-size: 13pt; border-bottom: 1px solid #abb5bf; margin: 17px 0 7px; padding-bottom: 3px; }
        h3 { font-size: 11pt; margin: 10px 0 3px; }
        p { margin: 3px 0; } ul { margin: 4px 0 9px; padding-left: 22px; }
        li { margin: 2px 0; } h2,h3 { break-after: avoid; }
        .contact { color: #384552; overflow-wrap: anywhere; }
        @media print { body { margin: 0; padding: 0; max-width: none; } }
        </style></head><body>""",
        "<h1>" + esc(resume.contact.name) + "</h1>",
        '<p class="contact">' + esc(" | ".join(_contact_lines(resume))) + "</p>",
    ]
    for title, rows in _sections(resume):
        parts.append("<section><h2>" + esc(title) + "</h2>")
        in_list = False
        for kind, value in rows:
            if kind == "bullet":
                if not in_list:
                    parts.append("<ul>")
                    in_list = True
                parts.append("<li>" + esc(value) + "</li>")
            else:
                if in_list:
                    parts.append("</ul>")
                    in_list = False
                tag = "h3" if kind == "subhead" else "p"
                parts.append(f"<{tag}>" + esc(value) + f"</{tag}>")
        if in_list:
            parts.append("</ul>")
        parts.append("</section>")
    return "\n".join([*parts, "</body></html>"])


def render_pdf(resume: TailoredResume, path: Path) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    # Optional custom TrueType fonts (e.g. for additional alphabets).
    regular_path = os.environ.get("RESUME_FONT_REGULAR")
    bold_path = os.environ.get("RESUME_FONT_BOLD")
    if not regular_path:
        candidate = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
        candidate_bold = candidate.with_name("DejaVuSans-Bold.ttf")
        if candidate.is_file() and candidate_bold.is_file():
            regular_path, bold_path = str(candidate), str(candidate_bold)
    regular, bold = "Helvetica", "Helvetica-Bold"
    if regular_path:
        pdfmetrics.registerFont(TTFont("ResumeRegular", regular_path))
        pdfmetrics.registerFont(TTFont("ResumeBold", bold_path or regular_path))
        regular, bold = "ResumeRegular", "ResumeBold"
    ink = colors.HexColor("#17212a")
    styles = {
        "name": ParagraphStyle("name", fontName=bold, fontSize=22, leading=26, textColor=ink, spaceAfter=5),
        "contact": ParagraphStyle("contact", fontName=regular, fontSize=10, leading=13, textColor=ink, spaceAfter=8),
        "heading": ParagraphStyle("heading", fontName=bold, fontSize=12, leading=15, textColor=ink, spaceBefore=10, spaceAfter=4, keepWithNext=True),
        "subhead": ParagraphStyle("subhead", fontName=bold, fontSize=10, leading=13, textColor=ink, spaceBefore=5, spaceAfter=3, keepWithNext=True),
        "body": ParagraphStyle("body", fontName=regular, fontSize=10, leading=14, textColor=ink, spaceAfter=4),
        "bullet": ParagraphStyle("bullet", fontName=regular, fontSize=10, leading=14, textColor=ink, leftIndent=11, firstLineIndent=-10, spaceAfter=2),
    }
    story = [
        Paragraph(html.escape(resume.contact.name), styles["name"]),
        Paragraph(html.escape(" | ".join(_contact_lines(resume))), styles["contact"]),
    ]
    for title, rows in _sections(resume):
        story.append(Paragraph(html.escape(title), styles["heading"]))
        for kind, value in rows:
            text = ("- " if kind == "bullet" else "") + value
            story.append(Paragraph(html.escape(text), styles[kind]))
        story.append(Spacer(1, 2))
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=42, rightMargin=42, topMargin=37, bottomMargin=37,
                            title=f"Resume - {resume.contact.name}", author=resume.contact.name)
    doc.build(story)


def compact_projection(resume: TailoredResume, max_projects: int | None = None, max_skills: int | None = None) -> TailoredResume:
    """Deterministic subset of a previously verified full resume."""
    if max_projects is not None and max_projects < 1:
        raise ValueError("max_projects must be at least 1.")
    if max_skills is not None and max_skills < 5:
        raise ValueError("max_skills must be at least 5.")
    rendered = resume.model_copy(deep=True)
    if max_projects is not None:
        rendered.projects = rendered.projects[:max_projects]
    if max_skills is not None:
        priority = list(dict.fromkeys([*rendered.summary_skill_sources, *rendered.skills]))
        rendered.skills = priority[:max_skills]
        rendered.skill_notes = {k:v for k,v in rendered.skill_notes.items() if k in rendered.skills}
    return rendered


def export_verified(master: MasterResume, resume: TailoredResume, jd: JobDescription,
                    gap: GapAnalysis, output_dir: Path, mode: str,
                    require_pdf: bool = False, *, max_projects: int | None = None,
                    max_skills: int | None = None) -> tuple[dict[str, Path], str | None]:
    """Verify the entire master-backed output, then optionally omit ranked content.
    
    Compact output is a projection of an already-verified object. It never
    alters facts, qualifiers, bullet variants or provenance; the full
    verified source and omitted IDs remain in the audit.
    """
    verified = assert_verified(master, resume)
    rendered = compact_projection(resume, max_projects, max_skills)
    output_dir.mkdir(parents=True, exist_ok=False)
    paths = {
        "markdown": output_dir / "resume.md",
        "html": output_dir / "resume.html",
        "audit": output_dir / "audit.json",
    }
    paths["markdown"].write_text(render_markdown(rendered), encoding="utf-8")
    paths["html"].write_text(render_html(rendered), encoding="utf-8")
    warning = None
    pdf_path = output_dir / "resume.pdf"
    try:
        render_pdf(rendered, pdf_path)
        if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
            raise RuntimeError("Empty PDF")
        paths["pdf"] = pdf_path
    except Exception as exc:
        pdf_path.unlink(missing_ok=True)
        if require_pdf:
            raise RuntimeError("PDF generation failed; Markdown/HTML are available.") from exc
        warning = f"PDF unavailable ({type(exc).__name__}); Markdown and HTML exported."
    sources = {b.id: b.text for g in [*master.experience, *master.projects] for b in g.bullets}
    audit = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "company": jd.company, "role": jd.role, "mode": mode,
        "master_sha256": master.fingerprint(),
        "source_document": master.source_document,
        "career_objective_original": master.career_objective,
        "gap_analysis": gap.model_dump(mode="json"),
        "verification": verified.model_dump(mode="json"),
        "tailored_resume": resume.model_dump(mode="json"),
        "rendered_resume": rendered.model_dump(mode="json"),
        "render_selection": {
            "max_projects": max_projects, "max_skills": max_skills,
            "included_project_ids": [p.source_id for p in rendered.projects],
            "omitted_project_ids": [p.source_id for p in resume.projects if p.source_id not in {q.source_id for q in rendered.projects}],
            "omitted_skills": [s for s in resume.skills if s not in rendered.skills],
            "included_bullet_ids": [b.source_id for g in [*rendered.experience, *rendered.projects] for b in g.bullets],
        },
        "bullet_provenance": [
            {"source_id": b.source_id, "source_text": sources[b.source_id], "variant_id": b.variant_id,
             "tailored_text": b.text}
            for g in [*resume.experience, *resume.projects] for b in g.bullets
        ],
        "outputs": {k: p.name for k, p in paths.items()},
        "warning": warning,
    }
    paths["audit"].write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return paths, warning
