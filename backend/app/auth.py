"""Accounts: email and password, with a session cookie. Each account sees only its own checks."""

import hashlib
import hmac
import secrets
import time
from collections import defaultdict
from datetime import timedelta
from functools import lru_cache

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import audit
from .config import get_settings
from .db import get_db
from .models import AuditEvent, Case, LoginSession, User, aware, utcnow
from .schemas import Credentials, SignUp, UserOut

COOKIE = "catfish_session"
MAX_FAILURES = 10  # wrong passwords per email address in each window
FAILURE_WINDOW = 5 * 60

router = APIRouter(prefix="/api/auth")
_failures: dict[str, list[float]] = defaultdict(list)


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=5)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt).hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)), bytes.fromhex(digest))


@lru_cache
def _decoy() -> str:
    return hash_password(secrets.token_hex(16))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _start_session(db: Session, user: User, response: Response) -> UserOut:
    s = get_settings()
    token = secrets.token_urlsafe(32)
    life = timedelta(days=s.session_days)
    db.add(LoginSession(token_hash=_token_hash(token), user_id=user.id, expires_at=utcnow() + life))
    db.commit()
    # SameSite=Lax keeps other sites from acting on the user's behalf.
    response.set_cookie(COOKIE, token, max_age=int(life.total_seconds()), httponly=True, samesite="lax",
                        secure=s.cookie_secure)
    return UserOut(email=user.email)


def current_user(catfish_session: str | None = Cookie(default=None), db: Session = Depends(get_db)) -> User:
    session = db.get(LoginSession, _token_hash(catfish_session)) if catfish_session else None
    if not session or aware(session.expires_at) < utcnow():
        raise HTTPException(401, "Sign in to continue")
    return session.user


def owned_case(db: Session, case_id: str, user: User) -> bool:
    """Whether this check is, or was before it was deleted, the user's."""
    if case := db.get(Case, case_id):
        return case.user_id == user.id
    events = db.scalars(select(AuditEvent).where(AuditEvent.case_id == case_id,
                                                 AuditEvent.action.in_(["case_created", "case_taken_over"])))
    return any(e.detail.get("user_id") == user.id for e in events)


def _take_over_old_checks(db: Session, user: User) -> None:
    old = list(db.scalars(select(Case).where(Case.user_id.is_(None))))
    for case in old:
        case.user_id = user.id
    db.commit()
    for case in old:
        audit.record("case_taken_over", actor=user.email, case_id=case.id, detail={"user_id": user.id})


@router.post("/signup", response_model=UserOut, status_code=201)
def sign_up(body: SignUp, response: Response, db: Session = Depends(get_db)):
    if not get_settings().allow_signups:
        raise HTTPException(403, "New accounts are turned off here")
    first = db.scalar(select(User.id).limit(1)) is None
    user = User(email=body.email, password_hash=hash_password(body.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, "There is already an account with this email. Sign in instead") from e
    if first:
        _take_over_old_checks(db, user)
    return _start_session(db, user, response)


@router.post("/login", response_model=UserOut)
def log_in(body: Credentials, response: Response, db: Session = Depends(get_db)):
    now = time.monotonic()
    recent = [t for t in _failures.pop(body.email, []) if now - t < FAILURE_WINDOW]
    if recent:
        _failures[body.email] = recent
    if len(recent) >= MAX_FAILURES:
        raise HTTPException(429, "Too many wrong passwords. Try again in a few minutes")
    user = db.scalar(select(User).where(User.email == body.email))
    # Hash something either way, so timing doesn't reveal which emails have accounts.
    if not check_password(body.password, user.password_hash if user else _decoy()) or not user:
        _failures[body.email].append(now)
        raise HTTPException(401, "Wrong email or password")
    _failures.pop(body.email, None)
    return _start_session(db, user, response)


@router.post("/logout", status_code=204)
def log_out(response: Response, catfish_session: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    if catfish_session:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == _token_hash(catfish_session)))
        db.commit()
    response.delete_cookie(COOKIE)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return UserOut(email=user.email)
