import httpx2
import pytest
from openai import AsyncOpenAI
from pydantic import SecretStr

from home_butler.agent.model import AgentBusyError, AgentNotReadyError, AgentUnavailableError
from home_butler.core.config import Settings
from home_butler.inputs import voice

# Voice notes to text against a stand-in HTTP transport. The key, model name, audio bytes
# and the words "heard" are test input; no request leaves the machine.

TEST_MODEL = "test-transcribe-model"
AUDIO = b"test audio bytes"

pytestmark = pytest.mark.anyio


def make_client(answer, sent=None):
    def handle(request):
        if sent is not None:
            sent.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return AsyncOpenAI(
        api_key="test-key",
        base_url="https://openai.test/v1",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handle)),
        max_retries=0,
    )


def error(status):
    return httpx2.Response(status, json={"error": {"message": "test error", "type": "test"}})


async def test_voice_note_becomes_text():
    sent = []
    client = make_client(httpx2.Response(200, json={"text": " 2 litres of milk \n"}), sent)
    text = await voice.transcribe_with(client, TEST_MODEL, AUDIO, "voice.ogg")
    assert text == "2 litres of milk"

    (request,) = sent
    assert request.url.path == "/v1/audio/transcriptions"
    body = request.content
    assert TEST_MODEL.encode() in body
    assert b'filename="voice.ogg"' in body
    assert AUDIO in body


@pytest.mark.parametrize(
    ("answer", "raised", "words"),
    [
        (error(401), AgentNotReadyError, "OPENAI_API_KEY"),
        (error(404), AgentNotReadyError, "TRANSCRIBE_MODEL"),
        (error(400), ValueError, "could not read that audio"),
        (error(429), AgentBusyError, "rate limiting"),
        (error(500), AgentUnavailableError, "could not be turned into text"),
        (httpx2.ConnectError("test outage"), AgentUnavailableError, "could not be turned"),
    ],
)
async def test_transcription_errors(answer, raised, words):
    with pytest.raises(raised, match=words):
        await voice.transcribe_with(make_client(answer), TEST_MODEL, AUDIO, "voice.ogg")


async def test_too_big_is_refused_before_sending():
    sent = []
    client = make_client(httpx2.Response(200, json={"text": "x"}), sent)
    with pytest.raises(ValueError, match="too long"):
        await voice.transcribe_with(client, TEST_MODEL, b"x" * (voice.MAX_BYTES + 1), "a.ogg")
    assert sent == []


def test_settings_are_required(monkeypatch):
    for name in ("OPENAI_API_KEY", "TRANSCRIBE_MODEL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(AgentNotReadyError, match="OPENAI_API_KEY"):
        voice.make_transcriber(Settings(_env_file=None))
    with pytest.raises(AgentNotReadyError, match="TRANSCRIBE_MODEL"):
        voice.make_transcriber(Settings(_env_file=None, openai_api_key=SecretStr("test-key")))
    ready = voice.make_transcriber(
        Settings(_env_file=None, openai_api_key=SecretStr("test-key"), transcribe_model=TEST_MODEL)
    )
    assert callable(ready)
