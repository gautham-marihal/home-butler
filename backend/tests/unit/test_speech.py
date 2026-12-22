import json

import httpx2
import pytest
from pydantic import SecretStr

from home_butler.agent.model import AgentBusyError, AgentNotReadyError, AgentUnavailableError
from home_butler.core.config import Settings
from home_butler.inputs import speech

# Spoken replies against a stand-in HTTP transport. The key, voice id, model and audio bytes
# are test input; no request leaves the machine.

KEY = "test-key"
VOICE = "test-voice"
MP3 = b"test mp3 bytes"

pytestmark = pytest.mark.anyio


def make_client(answer, sent=None):
    def handle(request):
        if sent is not None:
            sent.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return httpx2.AsyncClient(transport=httpx2.MockTransport(handle))


async def test_text_becomes_an_mp3():
    sent = []
    client = make_client(httpx2.Response(200, content=MP3), sent)
    audio = await speech.speak_with(client, KEY, VOICE, "test-model", "Milk is added.")
    assert audio == MP3

    (request,) = sent
    assert request.method == "POST"
    assert str(request.url).startswith(f"https://api.elevenlabs.io/v1/text-to-speech/{VOICE}?")
    assert request.url.params["output_format"] == speech.OUTPUT_FORMAT
    assert request.headers["xi-api-key"] == KEY
    assert json.loads(request.content) == {"text": "Milk is added.", "model_id": "test-model"}


async def test_no_model_lets_elevenlabs_choose():
    sent = []
    client = make_client(httpx2.Response(200, content=MP3), sent)
    await speech.speak_with(client, KEY, VOICE, None, "Hi")
    assert json.loads(sent[0].content) == {"text": "Hi"}


@pytest.mark.parametrize(
    ("answer", "raised", "words"),
    [
        (httpx2.Response(401), AgentNotReadyError, "ELEVENLABS_API_KEY"),
        (httpx2.Response(404), AgentNotReadyError, "ELEVENLABS_VOICE_ID"),
        (httpx2.Response(422), ValueError, "could not speak"),
        (httpx2.Response(429), AgentBusyError, "out of credits"),
        (httpx2.Response(500), AgentUnavailableError, "could not be made"),
        (httpx2.ConnectError("test outage"), AgentUnavailableError, "could not be made"),
    ],
)
async def test_speech_errors(answer, raised, words):
    with pytest.raises(raised, match=words):
        await speech.speak_with(make_client(answer), KEY, VOICE, None, "Hi")


def test_settings_are_required(monkeypatch):
    for name in ("ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID", "ELEVENLABS_MODEL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(AgentNotReadyError, match="ELEVENLABS_API_KEY"):
        speech.make_speaker(Settings(_env_file=None))
    with pytest.raises(AgentNotReadyError, match="ELEVENLABS_VOICE_ID"):
        speech.make_speaker(Settings(_env_file=None, elevenlabs_api_key=SecretStr(KEY)))
    ready = speech.make_speaker(
        Settings(_env_file=None, elevenlabs_api_key=SecretStr(KEY), elevenlabs_voice_id=VOICE)
    )
    assert callable(ready)
