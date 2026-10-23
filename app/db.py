"""Postgres via DATABASE_URL.

pytest uses sqlite:///:memory: from tests/conftest.py.
A manual check against local Postgres is README section "Local Postgres"
and scripts/local_postgres_check.py.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

_engine: Engine | None = None
_Session: sessionmaker[Session] | None = None


def database_url() -> str | None:
    url = os.environ.get("DATABASE_URL", "").strip()
    return url or None


def normalize_url(url: str) -> str:
    # RDS often returns postgres://, which SQLAlchemy does not route to psycopg.
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def get_engine() -> Engine:
    global _engine, _Session
    if _engine is None:
        url = database_url()
        if not url:
            raise RuntimeError("DATABASE_URL is not set")
        url = normalize_url(url)
        kwargs: dict = {}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
            if ":memory:" in url:
                # Without one shared connection, each checkout is a new empty database.
                kwargs["poolclass"] = StaticPool
        _engine = create_engine(url, **kwargs)
        _Session = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def reset_engine() -> None:
    global _engine, _Session
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _Session = None


@contextmanager
def session_scope() -> Iterator[Session]:
    get_engine()
    assert _Session is not None
    session = _Session()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db() -> None:
    # create_all is the schema step. There is no Alembic migration.
    from app.models import Base

    Base.metadata.create_all(get_engine())
