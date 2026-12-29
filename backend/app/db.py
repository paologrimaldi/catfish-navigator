from collections.abc import Iterator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


_settings = get_settings()
_connect_args = {"check_same_thread": False} if _settings.database_url.startswith("sqlite") else {}
engine = create_engine(_settings.database_url, connect_args=_connect_args)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db() -> None:
    from . import models  # noqa: F401  (register tables)

    Base.metadata.create_all(engine)
    # create_all never alters a table, so databases from before accounts need the owner column added.
    if "user_id" not in {c["name"] for c in inspect(engine).get_columns("cases")}:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE cases ADD COLUMN user_id VARCHAR(32) REFERENCES users(id) ON DELETE CASCADE"))
            conn.execute(text("CREATE INDEX ix_cases_user_id ON cases (user_id)"))


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
