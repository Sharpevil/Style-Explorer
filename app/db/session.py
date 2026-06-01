"""Engine + session wiring.

SQLite via SQLAlchemy (design §3). WAL mode + relaxed sync so the background
generation worker and multiple tailnet clients can read/write concurrently
without locking each other out.
"""
from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

_settings = get_settings()

engine: Engine = create_engine(
    _settings.db_url,
    # The worker thread and request handlers share this engine across threads.
    connect_args={"check_same_thread": False},
    future=True,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_conn, _connection_record):  # noqa: ANN001
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.close()


SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False,
    class_=Session,
    future=True,
)


def get_session() -> Iterator[Session]:
    """FastAPI dependency yielding a session that is always closed."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create all tables. Safe to call repeatedly (idempotent)."""
    from app.db import models  # noqa: F401  (register mappers)
    from app.db.models import Base

    Base.metadata.create_all(bind=engine)
    _ensure_columns()


# Lightweight additive migrations: SQLite create_all won't add columns to an
# existing table, so we ADD COLUMN for fields introduced after a DB already exists
# (e.g. an installed app's DB). Each entry: (table, column, column-def SQL).
_ADDED_COLUMNS = [
    ("generation", "external_path", "VARCHAR(1024)"),
    ("generation", "is_hidden", "BOOLEAN DEFAULT 0"),
    ("generation", "job_id", "INTEGER"),
    ("test_prompt", "regional", "TEXT"),
    ("combination_style", "uniform_weight", "FLOAT"),
    ("test_prompt", "width", "INTEGER"),
    ("test_prompt", "height", "INTEGER"),
    ("test_prompt", "hires", "BOOLEAN"),
    ("job", "priority", "INTEGER DEFAULT 0"),
    ("job", "origin", "VARCHAR(32)"),
]


def _ensure_columns() -> None:
    from sqlalchemy import text

    with engine.begin() as conn:
        for table, column, coldef in _ADDED_COLUMNS:
            cols = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            if column not in cols:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {coldef}")
