import asyncio
import hashlib
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .config import get_settings
from .db import get_db, init_db
from .models import AuditEvent, Case, Photo
from .photos.forensics import BadImage, clean_copy, open_image
from .photos.providers import ai_detector, reverse_providers
from .pipeline import run_case
from .schemas import (
    ATTESTATION_TEXT, PURPOSE_LABELS, AuditOut, CaseCreate, CaseOut, CaseSummary, DatapointOut, EvidenceOut,
    PhotoOut, SourceOut,
)
from .sensitive import ALLOWED_FIELDS
from .subject import Subject

MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PHOTOS = 8  # each one costs paid searches


def purge_expired(db: Session) -> int:
    now = datetime.now(timezone.utc)
    expired = [c for c in db.scalars(select(Case)) if _aware(c.expires_at) < now]
    for c in expired:
        _delete_case(db, c, actor="retention")
    return len(expired)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    os.makedirs(get_settings().upload_dir, exist_ok=True)
    from .db import SessionLocal

    with SessionLocal() as db:
        purge_expired(db)
    yield


app = FastAPI(title="Catfish Navigator", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _get_case(db: Session, case_id: str) -> Case:
    case = db.get(Case, case_id)
    if not case:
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
def create_case(body: CaseCreate, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    case = Case(
        subject_label=body.subject_label,
        inputs=body.subject.model_dump(),
        purpose=body.purpose,
        purpose_note=body.purpose_note,
        attested_by=body.attested_by,
        attested_at=now,
        attestation_text=ATTESTATION_TEXT,
        expires_at=now + timedelta(days=get_settings().retention_days),
    )
    db.add(case)
    db.commit()
    audit.record("case_created", actor=body.attested_by, case_id=case.id,
                 detail={"purpose": body.purpose, "purpose_note": body.purpose_note,
                         "inputs": body.subject.model_dump(), "attestation": ATTESTATION_TEXT})
    return _summary(case)


@app.get("/api/cases", response_model=list[CaseSummary])
def list_cases(db: Session = Depends(get_db)):
    purge_expired(db)
    return [_summary(c) for c in db.scalars(select(Case).order_by(Case.created_at.desc()))]


@app.post("/api/cases/{case_id}/photos", status_code=201)
async def upload_photo(case_id: str, file: UploadFile, db: Session = Depends(get_db)):
    case = _get_case(db, case_id)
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
    audit.record("photo_uploaded", actor=case.attested_by, case_id=case.id, detail={"sha256": digest})
    return {"id": photo.id, "sha256": digest}


@app.get("/api/cases/{case_id}/photos/{photo_id}/preview")
def photo_preview(case_id: str, photo_id: str, db: Session = Depends(get_db)):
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
def start_run(case_id: str, background: BackgroundTasks, db: Session = Depends(get_db)):
    case = _get_case(db, case_id)
    if case.status == "running":
        raise HTTPException(409, "This case is already running")
    case.status = "running"
    case.progress = ["Queued"]
    db.commit()
    background.add_task(run_case, case.id, case.attested_by)
    return _summary(case)


@app.get("/api/cases/{case_id}", response_model=CaseOut)
def get_case(case_id: str, db: Session = Depends(get_db)):
    c = _get_case(db, case_id)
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


@app.get("/api/cases/{case_id}/audit", response_model=list[AuditOut])
def case_audit(case_id: str, db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditEvent).where(AuditEvent.case_id == case_id).order_by(AuditEvent.id))
    return [AuditOut(ts=r.ts, actor=r.actor, action=r.action, allowed=r.allowed, detail=r.detail) for r in rows]


@app.delete("/api/cases/{case_id}", status_code=204)
def delete_case(case_id: str, db: Session = Depends(get_db)):
    case = _get_case(db, case_id)
    _delete_case(db, case, actor=case.attested_by)
