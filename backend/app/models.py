import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _uuid() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime) -> datetime:
    """SQLite hands dates back without a timezone."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LoginSession(Base):
    __tablename__ = "login_sessions"

    # Hash of the cookie value, so a leaked database can't be used to sign in.
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    user: Mapped[User] = relationship()


class Case(Base):
    __tablename__ = "cases"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    # Empty only for checks made before accounts existed; the first account takes those over.
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="created")  # created|running|done|failed
    progress: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    subject_label: Mapped[str] = mapped_column(String(200))
    # What the user supplied: names, aliases, handles, profile URLs, and what the
    # person told them about themselves ("claims").
    inputs: Mapped[dict] = mapped_column(JSON, default=dict)

    # Purpose attestation
    purpose: Mapped[str] = mapped_column(String(32))
    purpose_note: Mapped[str] = mapped_column(Text)
    attested_by: Mapped[str] = mapped_column(String(200))
    attested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    attestation_text: Mapped[str] = mapped_column(Text)

    verdict: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    photos: Mapped[list["Photo"]] = relationship(back_populates="case", cascade="all, delete-orphan")
    sources: Mapped[list["Source"]] = relationship(back_populates="case", cascade="all, delete-orphan")
    datapoints: Mapped[list["Datapoint"]] = relationship(back_populates="case", cascade="all, delete-orphan")


class Photo(Base):
    __tablename__ = "photos"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64))
    case: Mapped[Case] = relationship(back_populates="photos")
    check: Mapped["PhotoCheck | None"] = relationship(back_populates="photo", cascade="all, delete-orphan")


class PhotoCheck(Base):
    """Result of the latest photo checks. A separate table, so existing databases pick it up without a migration."""

    __tablename__ = "photo_checks"

    photo_id: Mapped[str] = mapped_column(ForeignKey("photos.id", ondelete="CASCADE"), primary_key=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    report: Mapped[dict] = mapped_column(JSON)  # photos.report.PhotoReport
    photo: Mapped[Photo] = relationship(back_populates="check")


class Source(Base):
    """A document fetched from a public source during a case run."""

    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    collector: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))  # official_api|profile_page|web_page|search_result
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    reliability: Mapped[float] = mapped_column(Float)
    # Probability this source is about the same person as the subject.
    match_score: Mapped[float] = mapped_column(Float, default=0.0)
    match_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    case: Mapped[Case] = relationship(back_populates="sources")


class Datapoint(Base):
    __tablename__ = "datapoints"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    field: Mapped[str] = mapped_column(String(32))
    value: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)
    rationale: Mapped[str] = mapped_column(Text)
    # Comparison against what the subject told the user: corroborates|contradicts|null
    claim_check: Mapped[str | None] = mapped_column(String(16), nullable=True)
    case: Mapped[Case] = relationship(back_populates="datapoints")
    evidence: Mapped[list["Evidence"]] = relationship(back_populates="datapoint", cascade="all, delete-orphan")


class Evidence(Base):
    __tablename__ = "evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    datapoint_id: Mapped[str] = mapped_column(ForeignKey("datapoints.id", ondelete="CASCADE"))
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    snippet: Mapped[str | None] = mapped_column(Text, nullable=True)
    weight: Mapped[float] = mapped_column(Float)
    datapoint: Mapped[Datapoint] = relationship(back_populates="evidence")
    source: Mapped[Source] = relationship()


class AuditEvent(Base):
    """Append-only log of who did what, including every outbound request."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Kept as a plain column (no FK) so the trail survives case deletion.
    case_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    allowed: Mapped[bool] = mapped_column(Boolean, default=True)
