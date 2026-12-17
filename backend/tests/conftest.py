from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from home_butler.api.app import create_app
from home_butler.api.deps import get_now
from home_butler.db.base import Base
from home_butler.db.session import get_session, make_engine

TODAY = date(2026, 12, 15)
# 10:00 in India on TODAY
NOW = datetime(2026, 12, 15, 4, 30, tzinfo=UTC)


@pytest.fixture
def session_factory() -> Iterator[sessionmaker[Session]]:
    engine = make_engine("sqlite://")  # same settings as the app, foreign keys on
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as s:
        yield s


@pytest.fixture
def client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app = create_app()

    def override() -> Iterator[Session]:
        with session_factory() as s:
            yield s
            s.commit()

    app.dependency_overrides[get_session] = override
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as c:
        yield c


@pytest.fixture
def anyio_backend() -> str:
    """Async tests run on asyncio, like the app."""
    return "asyncio"
