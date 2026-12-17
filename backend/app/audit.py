from typing import Any

from sqlalchemy.orm import Session

from .db import SessionLocal
from .models import AuditEvent


def record(
    action: str,
    *,
    actor: str,
    case_id: str | None = None,
    detail: dict[str, Any] | None = None,
    allowed: bool = True,
    db: Session | None = None,
) -> None:
    """Append an audit event. Uses its own session when none is given so that
    audit writes never get rolled back with the caller's transaction."""
    own = db is None
    session = db or SessionLocal()
    try:
        session.add(AuditEvent(case_id=case_id, actor=actor, action=action, detail=detail or {}, allowed=allowed))
        session.commit()
    finally:
        if own:
            session.close()
