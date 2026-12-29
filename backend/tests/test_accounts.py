from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, delete, inspect, text

from app import auth, db as dbmod
from app.config import get_settings
from app.db import SessionLocal
from app.models import Case, LoginSession, User
from app.reset_password import reset

from .images import jpeg
from .test_api import _payload

CREDS = {"email": "Kim@Example.com ", "password": "correct horse"}


def test_everything_about_checks_needs_an_account(anon):
    for method, path in (("get", "/api/cases"), ("post", "/api/cases"), ("get", "/api/cases/x"),
                         ("delete", "/api/cases/x"), ("post", "/api/cases/x/run"), ("post", "/api/cases/x/photos"),
                         ("get", "/api/cases/x/photos/y/preview"), ("get", "/api/cases/x/audit"),
                         ("get", "/api/cases/x/export.json"), ("get", "/api/cases/x/export.pdf")):
        assert getattr(anon, method)(path).status_code == 401, path


def test_accounts_cannot_see_each_others_checks(sign_in):
    a, b = sign_in(), sign_in()
    cid = a.post("/api/cases", json=_payload()).json()["id"]
    pid = a.post(f"/api/cases/{cid}/photos", files={"file": ("a.jpg", jpeg(), "image/jpeg")}).json()["id"]
    a.post(f"/api/cases/{cid}/run")
    assert [c["id"] for c in a.get("/api/cases").json()] == [cid]
    assert b.get("/api/cases").json() == []
    for path in ("", "/audit", "/export.json", "/export.pdf", f"/photos/{pid}/preview"):
        assert a.get(f"/api/cases/{cid}{path}").status_code == 200, path
        assert b.get(f"/api/cases/{cid}{path}").status_code == 404, path
    assert b.post(f"/api/cases/{cid}/run").status_code == 404
    assert b.post(f"/api/cases/{cid}/photos", files={"file": ("a.jpg", jpeg(), "image/jpeg")}).status_code == 404
    assert b.delete(f"/api/cases/{cid}").status_code == 404
    a.delete(f"/api/cases/{cid}")
    assert a.get(f"/api/cases/{cid}/audit").status_code == 200
    assert b.get(f"/api/cases/{cid}/audit").status_code == 404


def test_sign_up_in_and_out(anon):
    r = anon.post("/api/auth/signup", json=CREDS)
    assert r.status_code == 201 and r.json() == {"email": "kim@example.com"}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert anon.post("/api/auth/signup", json=CREDS).status_code == 409
    old = anon.cookies[auth.COOKIE]
    assert anon.post("/api/auth/logout").status_code == 204
    assert anon.get("/api/auth/me", headers={"Cookie": f"{auth.COOKIE}={old}"}).status_code == 401

    assert anon.post("/api/auth/login", json=CREDS | {"password": "wrong"}).status_code == 401
    assert anon.post("/api/auth/login", json=CREDS).status_code == 200
    assert anon.get("/api/auth/me").json() == {"email": "kim@example.com"}
    with SessionLocal() as db:
        user = db.query(User).filter_by(email="kim@example.com").one()
        assert "correct horse" not in user.password_hash
        db.query(LoginSession).filter_by(user_id=user.id).update(
            {"expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)})
        db.commit()
    assert anon.get("/api/auth/me").status_code == 401, "sessions run out"

    anon.post("/api/auth/login", json=CREDS)
    assert reset("kim@example.com", "another horse")
    assert anon.get("/api/auth/me").status_code == 401, "a reset signs out everywhere"
    assert anon.post("/api/auth/login", json=CREDS | {"password": "another horse"}).status_code == 200


def test_bad_sign_ups_and_switching_them_off(anon, monkeypatch):
    for bad in ({"password": "short"}, {"email": "nope"}):
        assert anon.post("/api/auth/signup", json=CREDS | {"email": "lee@example.com"} | bad).status_code == 422
    monkeypatch.setattr(get_settings(), "allow_signups", False)
    assert anon.post("/api/auth/signup", json=CREDS | {"email": "lee@example.com"}).status_code == 403


def test_password_guessing_is_slowed(anon, monkeypatch):
    monkeypatch.setattr(auth, "MAX_FAILURES", 2)
    creds = {"email": "guess@example.com", "password": "nope"}
    assert [anon.post("/api/auth/login", json=creds).status_code for _ in range(3)] == [401, 401, 429]


def test_first_account_takes_over_checks_from_before_accounts(sign_in):
    first = sign_in()
    cid = first.post("/api/cases", json=_payload()).json()["id"]
    with SessionLocal() as db:
        db.query(Case).update({"user_id": None})
        db.execute(delete(LoginSession))
        db.execute(delete(User))
        db.commit()
    owner, later = sign_in(), sign_in()
    assert cid in [c["id"] for c in owner.get("/api/cases").json()]
    assert later.get("/api/cases").json() == []


def test_older_databases_get_the_owner_column(tmp_path, monkeypatch):
    old = create_engine(f"sqlite:///{tmp_path}/old.db")
    with old.begin() as conn:
        conn.execute(text("CREATE TABLE cases (id VARCHAR(32) PRIMARY KEY)"))
        conn.execute(text("INSERT INTO cases VALUES ('kept')"))
    monkeypatch.setattr(dbmod, "engine", old)
    dbmod.init_db()
    dbmod.init_db()
    assert "user_id" in {c["name"] for c in inspect(old).get_columns("cases")}
    with old.connect() as conn:
        assert conn.execute(text("SELECT id, user_id FROM cases")).all() == [("kept", None)]
