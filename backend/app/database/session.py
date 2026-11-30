"""Explicit PostgreSQL engine and transactional session helpers."""

import os
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def create_database_engine(database_url: str | None = None) -> Engine:
    """Create an engine without connecting or reading credentials at import time."""
    url = database_url if database_url is not None else os.environ.get("DATABASE_URL")
    if not url or not url.strip():
        raise ValueError("DATABASE_URL must be configured.")
    if not url.startswith("postgresql+psycopg://"):
        raise ValueError("DATABASE_URL must use the postgresql+psycopg dialect.")
    return create_engine(url, pool_pre_ping=True, hide_parameters=True)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a factory bound to an explicitly managed engine."""
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Commit successful work, roll back failures, and always close the session."""
    with factory() as session:
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise
