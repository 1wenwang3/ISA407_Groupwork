"""SQLAlchemy engine/session setup and FastAPI dependency.

The project uses SQLite by default. Tests override ``get_db`` with an isolated
temporary database, so importing the app never touches test data.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.base import Base


def _connect_args(database_url: str) -> dict[str, object]:
    if database_url.startswith("sqlite"):
        # SQLite connections are used by FastAPI sync dependencies in worker threads.
        return {"check_same_thread": False}
    return {}


engine = create_engine(
    settings.database_url,
    connect_args=_connect_args(settings.database_url),
)
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def _ensure_sqlite_directory() -> None:
    url = make_url(settings.database_url)
    if url.get_backend_name() != "sqlite":
        return
    if not url.database or url.database == ":memory:":
        return
    Path(url.database).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


def init_db() -> None:
    """Create tables for local first-run use.

    Import the model package inside the function so metadata is fully
    registered before ``create_all`` runs.
    """

    import app.models  # noqa: F401  (registers ORM models on Base.metadata)

    _ensure_sqlite_directory()
    Base.metadata.create_all(bind=engine)

    # Idempotent, additive migrations for local databases created before the
    # review workbench existed. They add columns/tables only and never rewrite
    # story rows, raw evidence, danmaku samples or human annotations.
    from app.db.migrations import ensure_story_event_v5_schema, ensure_story_review_schema

    ensure_story_event_v5_schema(engine)
    ensure_story_review_schema(engine)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
