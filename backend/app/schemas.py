import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .photos.report import PhotoReport
from .subject import Subject

Purpose = Literal["dating", "marketplace", "business", "community", "other"]

ATTESTATION_TEXT = (
    "I am in contact with this person and I'm checking that they are who they say they are. "
    "I won't use the results to locate, harass, stalk or discriminate against anyone, "
    "and I understand this case and its use are logged."
)

PURPOSE_LABELS = {
    "dating": "Someone I met on a dating app or site",
    "marketplace": "A buyer, seller or landlord I'm dealing with",
    "business": "A business contact, recruiter or client",
    "community": "Someone I met in an online community or game",
    "other": "Something else",
}


class Credentials(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)

    @field_validator("email")
    @classmethod
    def normal_email(cls, v: str) -> str:
        v = v.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+", v):
            raise ValueError("Enter an email address.")
        return v


class SignUp(Credentials):
    @field_validator("password")
    @classmethod
    def long_enough(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Use at least 8 characters for the password.")
        return v


class UserOut(BaseModel):
    email: str


class CaseCreate(BaseModel):
    subject_label: str = Field(min_length=1, max_length=200,
                               description="How you refer to this person, e.g. 'Alex from Hinge'")
    subject: Subject
    purpose: Purpose
    purpose_note: str = Field(default="", max_length=2000, description="Optional extra context")
    attest: bool

    @field_validator("attest")
    @classmethod
    def must_attest(cls, v: bool) -> bool:
        if not v:
            raise ValueError("You must confirm the attestation to create a case.")
        return v

    @field_validator("subject")
    @classmethod
    def needs_something(cls, s: Subject) -> Subject:
        if not (s.names or s.aliases or s.handles or s.profile_urls):
            raise ValueError("Give at least one name, alias, handle or profile URL.")
        return s


class EvidenceOut(BaseModel):
    source_id: str
    url: str
    kind: str
    collector: str
    match_score: float
    snippet: str | None
    weight: float


class DatapointOut(BaseModel):
    id: str
    field: str
    label: str
    value: str
    confidence: float
    rationale: str
    claim_check: str | None
    evidence: list[EvidenceOut]


class SourceOut(BaseModel):
    id: str
    collector: str
    kind: str
    url: str
    title: str | None
    reliability: float
    match_score: float
    match_rationale: str | None
    excerpt: str | None


class CaseSummary(BaseModel):
    id: str
    subject_label: str
    status: str
    created_at: datetime
    expires_at: datetime
    score: int | None = None
    label: str | None = None


class PhotoOut(BaseModel):
    id: str
    filename: str
    report: PhotoReport | None


class CaseOut(CaseSummary):
    subject: Subject
    purpose: str
    purpose_note: str
    attested_by: str
    attested_at: datetime
    progress: list[str]
    error: str | None
    photos: list[PhotoOut]
    verdict: dict | None
    datapoints: list[DatapointOut]
    sources: list[SourceOut]


class AuditOut(BaseModel):
    ts: datetime
    actor: str
    action: str
    allowed: bool
    detail: dict
