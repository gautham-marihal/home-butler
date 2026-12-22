from functools import lru_cache
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from home_butler.core.config import get_settings

# --------------------------------------------------
# 1. CREATE THE DATABASE ENGINE
# --------------------------------------------------


def make_engine(url):
    if not url.startswith("sqlite"):
        return create_engine(url)

    in_memory = url in {"sqlite://", "sqlite:///:memory:"}

    # Make sure the folder for the database file exists
    if not in_memory:
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(
        url,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool if in_memory else None,
    )

    # SQLite ignores foreign keys unless asked.
    # WAL lets the bot and the web page write at the same time.
    @event.listens_for(engine, "connect")
    def on_connect(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        if not in_memory:
            cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    return engine


# --------------------------------------------------
# 2. SESSIONS
# --------------------------------------------------


@lru_cache
def get_sessionmaker():
    engine = make_engine(get_settings().database_url)
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_session():
    # FastAPI dependency: one session per request, committed on success
    session = get_sessionmaker()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
