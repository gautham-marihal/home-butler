import json

import httpx2
import pytest
from openai import AsyncOpenAI
from pydantic import SecretStr

from home_butler.agent.model import AgentBusyError, AgentNotReadyError, AgentUnavailableError
from home_butler.agent.openai_model import OpenAIChatModel, make_openai_model
from home_butler.core.config import Settings
from home_butler.db.models import AgentItemKind

# The OpenAI model against a stand-in HTTP transport. Keys, model name, ids and answers
# below are test input; no request leaves the machine.

TEST_MODEL = "test-model"
TOOL = {
    "name": "get_plan",
    "description": "Test tool",
    "parameters": {"type": "object", "properties": {}, "required": []},
}

REASONING = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "test-sealed"}
CALL = {
    "type": "function_call",
    "id": "fc_1",
    "call_id": "call_1",
    "name": "get_plan",
    "arguments": '{"cover_days": null}',
    "status": "completed",
}
MESSAGE = {
    "type": "message",
    "id": "msg_1",
    "role": "assistant",
    "status": "completed",
    "content": [{"type": "output_text", "text": "Test reply", "annotations": []}],
}


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


def response(output, status="completed"):
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 0,
        "model": TEST_MODEL,
        "status": status,
        "output": output,
        "tools": [],
        "tool_choice": "auto",
        "parallel_tool_calls": True,
    }


def make_model(answer, sent=None):
    # The model with a fake transport: it records each request body in `sent`
    def handle(request):
        if sent is not None:
            sent.append(json.loads(request.content))
        if isinstance(answer, Exception):
            raise answer
        return answer

    client = AsyncOpenAI(
        api_key="test-key",
        base_url="https://openai.test/v1",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handle)),
        max_retries=0,
    )
    return OpenAIChatModel(client, TEST_MODEL)


async def step(model, history=None):
    return await model.step(instructions="Test instructions", history=history or [], tools=[TOOL])


def error(status):
    return httpx2.Response(status, json={"error": {"message": "test error", "type": "test"}})


# --------------------------------------------------
# 2. REQUESTS AND ANSWERS
# --------------------------------------------------


@pytest.mark.anyio
async def test_request_keeps_nothing_at_openai():
    sent = []
    model = make_model(httpx2.Response(200, json=response([MESSAGE])), sent)
    history = [{"role": "user", "content": "Test message"}]
    await step(model, history)
    (body,) = sent
    assert body["model"] == TEST_MODEL
    assert body["store"] is False
    assert body["include"] == ["reasoning.encrypted_content"]
    assert body["instructions"] == "Test instructions"
    assert body["input"] == history
    assert body["tools"] == [
        {
            "type": "function",
            "name": "get_plan",
            "description": "Test tool",
            "parameters": TOOL["parameters"],
            "strict": True,
        }
    ]


@pytest.mark.anyio
async def test_answer_is_read_into_items_and_calls():
    bad = CALL | {"id": "fc_2", "call_id": "call_2", "arguments": "not json"}
    model = make_model(httpx2.Response(200, json=response([REASONING, CALL, bad, MESSAGE])))
    result = await step(model)
    assert [i["kind"] for i in result["items"]] == [
        AgentItemKind.OTHER,
        AgentItemKind.TOOL_CALL,
        AgentItemKind.TOOL_CALL,
        AgentItemKind.ASSISTANT,
    ]
    assert result["items"][0]["payload"]["encrypted_content"] == "test-sealed"  # sent back later
    assert result["calls"] == [
        {
            "call_id": "call_1",
            "name": "get_plan",
            "arguments": {"cover_days": None},
            "raw_arguments": '{"cover_days": null}',
        },
        {
            "call_id": "call_2",
            "name": "get_plan",
            "arguments": None,
            "raw_arguments": "not json",
        },
    ]
    assert (result["text"], result["cut_short"]) == ("Test reply", False)


@pytest.mark.anyio
async def test_refusal_and_incomplete_are_cut_short():
    refusal = MESSAGE | {"content": [{"type": "refusal", "refusal": "Test refusal"}]}
    refused = await step(make_model(httpx2.Response(200, json=response([refusal]))))
    assert (refused["text"], refused["cut_short"]) == ("Test refusal", True)
    partial = await step(make_model(httpx2.Response(200, json=response([], "incomplete"))))
    assert partial["cut_short"] is True


def test_items_the_app_adds():
    model = make_model(httpx2.Response(200, json=response([])))
    assert model.user_item("Hi")["payload"] == {"role": "user", "content": "Hi"}
    assert model.note_item("Note")["payload"] == {"role": "developer", "content": "Note"}
    call = {"call_id": "call_1", "name": "get_plan", "arguments": {}, "raw_arguments": "{}"}
    output = model.tool_output_item(call, '{"ok":1}')
    assert output["payload"] == {
        "type": "function_call_output",
        "call_id": "call_1",
        "output": '{"ok":1}',
    }


# --------------------------------------------------
# 3. ERRORS AND SETTINGS
# --------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("answer", "raised", "words"),
    [
        (error(401), AgentNotReadyError, "OPENAI_API_KEY"),
        (error(403), AgentNotReadyError, "OPENAI_API_KEY"),
        (error(404), AgentNotReadyError, "AGENT_MODEL"),
        (error(429), AgentBusyError, "rate limiting"),
        (error(500), AgentUnavailableError, "could not be reached"),
        (httpx2.ConnectError("test outage"), AgentUnavailableError, "could not be reached"),
    ],
)
async def test_provider_errors(answer, raised, words):
    with pytest.raises(raised, match=words):
        await step(make_model(answer))


def test_settings_are_required(monkeypatch):
    for name in ("OPENAI_API_KEY", "AGENT_MODEL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(AgentNotReadyError, match="OPENAI_API_KEY"):
        make_openai_model(Settings(_env_file=None))
    with pytest.raises(AgentNotReadyError, match="AGENT_MODEL"):
        make_openai_model(Settings(_env_file=None, openai_api_key=SecretStr("test-key")))
    ready = make_openai_model(
        Settings(_env_file=None, openai_api_key=SecretStr("test-key"), agent_model=TEST_MODEL)
    )
    assert ready.provider == "openai"
