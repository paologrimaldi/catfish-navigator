import asyncio
import hashlib
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import audit, auth, exports
from .auth import current_user
from .config import get_settings
from .db import SessionLocal, get_db, init_db
from .models import AuditEvent, Case, LoginSession, Photo, User, aware
from .photos.forensics import BadImage, clean_copy, open_image
from .photos.providers import ai_detector, reverse_providers
from .pipeline import run_case
from .schemas import (
    ATTESTATION_TEXT, PURPOSE_LABELS, AuditOut, CaseCreate, CaseOut, CaseSummary, DatapointOut, EvidenceOut,
    PhotoOut, SourceOut,
)
from .sensitive import ALLOWED_FIELDS
from .subject import Subject

log = logging.getLogger(__name__)

MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PHOTOS = 8  # each one costs paid searches


def purge_expired(db: Session) -> int:
    now = datetime.now(timezone.utc)
    db.execute(delete(LoginSession).where(LoginSession.expires_at < now))
    db.commit()
    expired = [c for c in db.scalars(select(Case)) if aware(c.expires_at) < now]
    for c in expired:
        _delete_case(db, c, actor="retention")
    return len(expired)


def _delete_case(db: Session, case: Case, actor: str) -> None:
    for p in case.photos:
        try:
            os.remove(p.path)
        except FileNotFoundError:
            pass
    cid = case.id
    db.delete(case)
    db.commit()
    audit.record("case_deleted", actor=actor, case_id=cid)


def _purge_once() -> None:
    with SessionLocal() as db:
        purge_expired(db)


async def _retention_job() -> None:
    while True:
        try:
            await asyncio.to_thread(_purge_once)
        except Exception:  # try again next hour
            log.exception("retention job failed")
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    os.makedirs(get_settings().upload_dir, exist_ok=True)
    task = asyncio.create_task(_retention_job())
    yield
    task.cancel()


app = FastAPI(title="Catfish Navigator", version="0.3.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(auth.router)


def _get_case(db: Session, case_id: str, user: User) -> Case:
    case = db.get(Case, case_id)
    if not case or case.user_id != user.id:
        raise HTTPException(404, "Case not found")
    return case


def _summary(c: Case) -> CaseSummary:
    v = c.verdict or {}
    return CaseSummary(id=c.id, subject_label=c.subject_label, status=c.status, created_at=c.created_at,
                       expires_at=c.expires_at, score=v.get("score"), label=v.get("label"))


@app.get("/api/health")
def health():
    s = get_settings()
    return {"ok": True, "collector_mode": s.collector_mode, "llm_provider": s.llm_provider,
            "web_search": bool(s.brave_search_api_key),
            "reverse_image_search": bool(reverse_providers()), "ai_image_check": ai_detector() is not None}


@app.get("/api/attestation")
def attestation():
    return {"text": ATTESTATION_TEXT, "purposes": PURPOSE_LABELS, "retention_days": get_settings().retention_days}


@app.post("/api/cases", response_model=CaseSummary, status_code=201)
def create_case(body: CaseCreate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    now = datetime.now(timezone.utc)
    case = Case(
        subject_label=body.subject_label,
        inputs=body.subject.model_dump(),
        purpose=body.purpose,
        purpose_note=body.purpose_note,
        user_id=user.id,
        attested_by=user.email,
        attested_at=now,
        attestation_text=ATTESTATION_TEXT,
        expires_at=now + timedelta(days=get_settings().retention_days),
    )
    db.add(case)
    db.commit()
    audit.record("case_created", actor=user.email, case_id=case.id,
                 detail={"user_id": user.id, "purpose": body.purpose, "purpose_note": body.purpose_note,
                         "inputs": body.subject.model_dump(), "attestation": ATTESTATION_TEXT})
    return _summary(case)


@app.get("/api/cases", response_model=list[CaseSummary])
def list_cases(db: Session = Depends(get_db), user: User = Depends(current_user)):
    purge_expired(db)
    return [_summary(c) for c in db.scalars(select(Case).where(Case.user_id == user.id).order_by(Case.created_at.desc()))]


@app.post("/api/cases/{case_id}/photos", status_code=201)
async def upload_photo(case_id: str, file: UploadFile, db: Session = Depends(get_db), user: User = Depends(current_user)):
    case = _get_case(db, case_id, user)
    data = await file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(413, "Photo is larger than 10 MB")
    try:
        await asyncio.to_thread(open_image, data)
    except BadImage as e:
        raise HTTPException(415, str(e)) from e
    digest = hashlib.sha256(data).hexdigest()
    if existing := next((p for p in case.photos if p.sha256 == digest), None):
        return {"id": existing.id, "sha256": digest}
    if len(case.photos) >= MAX_PHOTOS:
        raise HTTPException(409, f"A check can hold up to {MAX_PHOTOS} photos")
    ext = os.path.splitext(file.filename or "")[1].lower()[:8] or ".img"
    path = os.path.join(get_settings().upload_dir, f"{case.id}-{digest[:16]}{ext}")
    with open(path, "wb") as fh:
        fh.write(data)
    photo = Photo(case_id=case.id, filename=(file.filename or "photo")[:255], path=path, sha256=digest)
    db.add(photo)
    db.commit()
    audit.record("photo_uploaded", actor=user.email, case_id=case.id, detail={"sha256": digest})
    return {"id": photo.id, "sha256": digest}


@app.get("/api/cases/{case_id}/photos/{photo_id}/preview")
def photo_preview(case_id: str, photo_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _get_case(db, case_id, user)
    photo = db.get(Photo, photo_id)
    if not photo or photo.case_id != case_id:
        raise HTTPException(404, "Photo not found")
    try:
        with open(photo.path, "rb") as fh:
            small = clean_copy(fh.read(), max_side=480)
    except (OSError, BadImage) as e:
        raise HTTPException(404, "Photo not readable") from e
    return Response(small, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@app.post("/api/cases/{case_id}/run", response_model=CaseSummary, status_code=202)
def start_run(case_id: str, background: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(current_user)):
    case = _get_case(db, case_id, user)
    if case.status == "running":
        raise HTTPException(409, "This case is already running")
    case.status = "running"
    case.progress = ["Queued"]
    db.commit()
    background.add_task(run_case, case.id, user.email)
    return _summary(case)


@app.get("/api/cases/{case_id}", response_model=CaseOut)
def get_case(case_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return _case_out(_get_case(db, case_id, user))


def _case_out(c: Case) -> CaseOut:
    sources = {s.id: s for s in c.sources}
    dps = [
        DatapointOut(
            id=d.id, field=d.field, label=ALLOWED_FIELDS.get(d.field, d.field), value=d.value,
            confidence=d.confidence, rationale=d.rationale, claim_check=d.claim_check,
            evidence=[
                EvidenceOut(source_id=e.source_id, url=sources[e.source_id].url, kind=sources[e.source_id].kind,
                            collector=sources[e.source_id].collector, match_score=sources[e.source_id].match_score,
                            snippet=e.snippet, weight=e.weight)
                for e in d.evidence if e.source_id in sources
            ],
        )
        for d in sorted(c.datapoints, key=lambda d: (list(ALLOWED_FIELDS).index(d.field)
                                                     if d.field in ALLOWED_FIELDS else 99, -d.confidence))
    ]
    s = _summary(c)
    return CaseOut(
        **s.model_dump(),
        subject=Subject.model_validate(c.inputs), purpose=c.purpose, purpose_note=c.purpose_note,
        attested_by=c.attested_by, attested_at=c.attested_at, progress=c.progress or [], error=c.error,
        photos=[PhotoOut(id=p.id, filename=p.filename, report=p.check.report if p.check else None) for p in c.photos], verdict=c.verdict, datapoints=dps,
        sources=[SourceOut(id=x.id, collector=x.collector, kind=x.kind, url=x.url, title=x.title,
                           reliability=x.reliability, match_score=x.match_score,
                           match_rationale=x.match_rationale, excerpt=x.excerpt)
                 for x in sorted(c.sources, key=lambda x: -x.match_score)],
    )


@app.get("/api/cases/{case_id}/export.{fmt}")
def export_case(case_id: str, fmt: Literal["json", "pdf"], db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    case = _get_case(db, case_id, user)
    if case.status != "done" or not case.verdict:
        raise HTTPException(409, "Run the check first, then export it")
    report = exports.build_report(_case_out(case))
    content = exports.to_pdf(report) if fmt == "pdf" else exports.to_json(report)
    audit.record("case_exported", actor=user.email, case_id=case.id, detail={"format": fmt})
    return Response(content, media_type=f"application/{fmt}", headers={
        "Content-Disposition": f'attachment; filename="{exports.filename(case.subject_label, fmt)}"',
        "Cache-Control": "private, no-store"})


@app.get("/api/cases/{case_id}/audit", response_model=list[AuditOut])
def case_audit(case_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not auth.owned_case(db, case_id, user):
        raise HTTPException(404, "Case not found")
    rows = db.scalars(select(AuditEvent).where(AuditEvent.case_id == case_id).order_by(AuditEvent.id))
    return [AuditOut(ts=r.ts, actor=r.actor, action=r.action, allowed=r.allowed, detail=r.detail) for r in rows]


@app.delete("/api/cases/{case_id}", status_code=204)
def delete_case(case_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    case = _get_case(db, case_id, user)
    _delete_case(db, case, actor=user.email)
