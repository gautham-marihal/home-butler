import json

import httpx2
import pytest
from openai import AsyncOpenAI
from pydantic import SecretStr

from home_butler.agent.model import AgentBusyError, AgentNotReadyError, AgentUnavailableError
from home_butler.core.config import Settings
from home_butler.inputs import photos

# Reading photos against a stand-in HTTP transport. The key, model name, image bytes and
# what the "model" read are all test input; no request leaves the machine.

TEST_MODEL = "test-vision-model"
IMAGE = b"test image bytes"

pytestmark = pytest.mark.anyio


def answer(reading, status="completed"):
    message = {
        "type": "message",
        "id": "msg_1",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": json.dumps(reading), "annotations": []}],
    }
    body = {
        "id": "resp_1",
        "object": "response",
        "created_at": 0,
        "model": TEST_MODEL,
        "status": status,
        "output": [message],
        "tools": [],
        "tool_choice": "auto",
        "parallel_tool_calls": True,
    }
    return httpx2.Response(200, json=body)


def make_client(reply, sent=None):
    def handle(request):
        if sent is not None:
            sent.append(json.loads(request.content))
        if isinstance(reply, Exception):
            raise reply
        return reply

    return AsyncOpenAI(
        api_key="test-key",
        base_url="https://openai.test/v1",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handle)),
        max_retries=0,
    )


def error(status):
    return httpx2.Response(status, json={"error": {"message": "test error", "type": "test"}})


READ = {
    "kind": "bill",
    "store": " Test Mart ",
    "bought_on": "2026-12-14",
    "total": 580.5,
    "lines": [
        {"name": "Rice", "amount": 5, "unit": "kg", "price": 480},
        {"name": "Milk", "amount": 0, "unit": "l", "price": 100.5},
    ],
}


# --------------------------------------------------
# 1. THE REQUEST AND THE ANSWER
# --------------------------------------------------


async def test_photo_is_read_into_a_checked_list():
    sent = []
    client = make_client(answer(READ), sent)
    reading = await photos.read_with(
        client, TEST_MODEL, [(IMAGE, "image/jpeg")], ["Rice", "Milk"], "this is the bill"
    )
    assert reading == {
        "kind": "bill",
        "store": "Test Mart",
        "bought_on": "2026-12-14",
        "total_paise": 58050,
        "lines": [
            {"name": "Rice", "amount": 5, "unit": "kg", "price_paise": 48000},
            {"name": "Milk", "amount": None, "unit": None, "price_paise": 10050},
        ],
    }

    (body,) = sent
    assert body["model"] == TEST_MODEL
    assert body["store"] is False
    assert body["text"]["format"]["type"] == "json_schema"
    assert body["text"]["format"]["strict"] is True
    text, image = body["input"][0]["content"]
    assert "Household's items: Rice, Milk" in text["text"]
    assert "The household says: this is the bill" in text["text"]
    assert image["type"] == "input_image"
    assert image["image_url"].startswith("data:image/jpeg;base64,")


def test_bad_values_are_dropped():
    reading = photos.clean_reading(
        {
            "kind": "poster",
            "store": "",
            "bought_on": "14/12/2026",
            "total": -5,
            "lines": [
                {"name": "  ", "amount": 1, "unit": "kg", "price": 1},
                {"name": "Oil", "amount": 1, "unit": "bottle", "price": True},
                "not a line",
                {"name": "Salt", "amount": 1, "unit": "kg", "price": 20},
            ],
        }
    )
    assert reading == {
        "kind": "unclear",
        "store": None,
        "bought_on": None,
        "total_paise": None,
        "lines": [
            {"name": "Oil", "amount": None, "unit": None, "price_paise": None},
            {"name": "Salt", "amount": 1, "unit": "kg", "price_paise": 2000},
        ],
    }
    assert photos.clean_reading("nonsense")["kind"] == "unclear"


# --------------------------------------------------
# 2. ERRORS AND SETTINGS
# --------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "raised", "words"),
    [
        (error(401), AgentNotReadyError, "OPENAI_API_KEY"),
        (error(404), AgentNotReadyError, "AGENT_MODEL"),
        (error(400), ValueError, "may not read images"),
        (error(429), AgentBusyError, "rate limiting"),
        (error(500), AgentUnavailableError, "could not be read"),
        (httpx2.ConnectError("test outage"), AgentUnavailableError, "could not be read"),
        (answer(READ, status="incomplete"), ValueError, "could not finish"),
    ],
)
async def test_reading_errors(reply, raised, words):
    with pytest.raises(raised, match=words):
        await photos.read_with(make_client(reply), TEST_MODEL, [(IMAGE, "image/jpeg")], [])


async def test_too_big_is_refused_before_sending():
    sent = []
    big = b"x" * (photos.MAX_BYTES + 1)
    with pytest.raises(ValueError, match="too big"):
        await photos.read_with(
            make_client(answer(READ), sent), TEST_MODEL, [(big, "image/png")], []
        )
    assert sent == []


def test_settings_are_required(monkeypatch):
    for name in ("OPENAI_API_KEY", "AGENT_MODEL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(AgentNotReadyError, match="OPENAI_API_KEY"):
        photos.make_photo_reader(Settings(_env_file=None))
    with pytest.raises(AgentNotReadyError, match="AGENT_MODEL"):
        photos.make_photo_reader(Settings(_env_file=None, openai_api_key=SecretStr("test-key")))
    ready = photos.make_photo_reader(
        Settings(_env_file=None, openai_api_key=SecretStr("test-key"), agent_model=TEST_MODEL)
    )
    assert callable(ready)
