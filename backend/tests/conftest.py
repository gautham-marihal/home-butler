from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from home_butler.agent.model import AgentNotReadyError
from home_butler.api.app import create_app
from home_butler.api.deps import get_agent_locks, get_agent_model, get_now
from home_butler.db.base import Base
from home_butler.db.session import get_session, make_engine
from home_butler.meals import photos

# Test dates: TODAY is a Tuesday, and NOW is 10:00 in India on TODAY
TODAY = date(2026, 12, 15)
NOW = datetime(2026, 12, 15, 4, 30, tzinfo=UTC)
TEST_PHONE = "9000000001"  # a test input: the phone number on order previews


# --------------------------------------------------
# 1. DATABASE
# --------------------------------------------------


@pytest.fixture
def session_factory():
    engine = make_engine("sqlite://")  # same settings as the app, foreign keys on
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def session(session_factory):
    with session_factory() as s:
        yield s


# --------------------------------------------------
# 2. THE APP
# --------------------------------------------------


def no_agent_model():
    # Tests never reach a real model, whatever .env holds; agent tests use a fake
    raise AgentNotReadyError("No agent model in tests")


@pytest.fixture
def client(session_factory):
    app = create_app()

    def override():
        with session_factory() as s:
            yield s
            s.commit()

    locks = {}
    app.dependency_overrides[get_session] = override
    app.dependency_overrides[get_now] = lambda: NOW
    app.dependency_overrides[get_agent_model] = no_agent_model
    app.dependency_overrides[get_agent_locks] = lambda: locks
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def dish_photos(monkeypatch, tmp_path):
    # Tests never reach Unsplash or OpenAI, whatever .env holds; photo tests put fakes in here
    sources = {"search": None, "report": None, "draw": None, "folder": tmp_path / "dish_photos"}
    monkeypatch.setattr(photos, "shared_sources", lambda: sources)
    return sources


@pytest.fixture
def anyio_backend():
    # Async tests run on asyncio, like the app
    return "asyncio"
