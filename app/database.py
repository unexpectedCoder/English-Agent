"""Database engine, session factory, and declarative base for the app.

The database URL defaults to the SQLite file at ``/data/english-agent.db``
(the bind-mounted data directory in production) and can be overridden with
the ``DATABASE_URL`` environment variable, which tests rely on.
"""

import os

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:////data/english-agent.db")

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


class Base(DeclarativeBase):
    """Declarative base class that all ORM models inherit from."""


def get_db():
    """Yield a database session and always close it afterwards.

    Intended to be used as a FastAPI dependency so each request gets
    its own short-lived session.
    """
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()
