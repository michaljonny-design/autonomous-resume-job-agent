"""Strict input/output contracts. Source text is the only fact authority."""
from __future__ import annotations

import hashlib
import json
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r"^[^\r\n\x00-\x1f\x7f]+$")]
ID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")]
Score = Annotated[float, Field(ge=0, le=100)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_assignment=True)


class Contact(StrictModel):
    name: Line
    email: Line
    location: Line | None = None
    phone: Line | None = None
    links: list[Line] = Field(default_factory=list)


class Education(StrictModel):
    degree: Line
    institution: Line
    dates: Line | None = None
    details: list[Line] = Field(default_factory=list)


class Certification(StrictModel):
    name: Line
    issuer: Line
    dates: Line | None = None
    location: Line | None = None


class SourceBullet(StrictModel):
    id: ID
    text: Line


class Project(StrictModel):
    id: ID
    name: Line
    dates: Line | None = None
    role: Line | None = None
    technologies: list[Line] = Field(default_factory=list)
    bullets: list[SourceBullet] = Field(min_length=1)


class Experience(StrictModel):
    id: ID
    title: Line
    company: Line
    dates: Line | None = None
    bullets: list[SourceBullet] = Field(min_length=1)


class MasterResume(StrictModel):
    contact: Contact
    summary: Line | None = None
    skills: list[Line] = Field(min_length=1)
    skill_notes: dict[Line, Line] = Field(default_factory=dict)
    source_document: Line | None = None
    career_objective: Line | None = None
    certifications: list[Certification] = Field(default_factory=list)
    strengths: list[Line] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_evidence(self) -> Self:
        if len({s.casefold() for s in self.skills}) != len(self.skills):
            raise ValueError("Skills must be unique (case-insensitive).")
        if not set(self.skill_notes) <= set(self.skills):
            raise ValueError('Skill notes must refer to declared skill names.')
        groups = [*self.experience, *self.projects]
        ids = [g.id for g in groups] + [b.id for g in groups for b in g.bullets]
        if len(ids) != len(set(ids)):
            raise ValueError("Project, experience and bullet IDs must be globally unique.")
        return self

    def fingerprint(self) -> str:
        encoded = json.dumps(self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


class JobDescription(StrictModel):
    company: Line
    role: Line
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    profile: Line = 'generic'


class GapAnalysis(StrictModel):
    profile: Line = 'generic'
    required: list[Line]
    preferred: list[Line]
    matched_required: list[Line]
    matched_preferred: list[Line]
    missing_required: list[Line]
    missing_preferred: list[Line]
    unclassified: list[Line] = Field(default_factory=list)
    match_score: Score | None = None
    required_match_score: Score | None = None


class BulletChoice(StrictModel):
    source_id: ID
    variant_id: Annotated[int, Field(ge=0)]


class GroupPlan(StrictModel):
    group_id: ID
    bullets: list[BulletChoice] = Field(min_length=1)


class TailorPlan(StrictModel):
    summary_skills: list[Line] = Field(max_length=5)
    groups: list[GroupPlan]


class TailoredBullet(StrictModel):
    source_id: ID
    variant_id: Annotated[int, Field(ge=0)]
    text: Line


class TailoredProject(StrictModel):
    source_id: ID
    name: Line
    dates: Line | None = None
    role: Line | None = None
    technologies: list[Line] = Field(default_factory=list)
    bullets: list[TailoredBullet] = Field(min_length=1)


class TailoredExperience(StrictModel):
    source_id: ID
    title: Line
    company: Line
    dates: Line | None = None
    bullets: list[TailoredBullet] = Field(min_length=1)


class TailoredResume(StrictModel):
    master_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    contact: Contact
    summary: Line | None = None
    summary_skill_sources: list[Line] = Field(max_length=5)
    skills: list[Line]
    skill_notes: dict[Line, Line] = Field(default_factory=dict)
    certifications: list[Certification] = Field(default_factory=list)
    strengths: list[Line] = Field(default_factory=list)
    education: list[Education]
    projects: list[TailoredProject]
    experience: list[TailoredExperience]


class VerificationResult(StrictModel):
    valid: bool
    unsupported_skills: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    verified_bullets: int = Field(ge=0)
