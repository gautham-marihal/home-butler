import logging

import httpx2

from home_butler.agent.model import AgentBusyError, AgentNotReadyError, AgentUnavailableError

# Spoken replies with ElevenLabs text-to-speech. When someone sends a voice note, the bot
# answers with a voice note too (and the same words as text).
# API: POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}, header xi-api-key,
# body {"text", "model_id"}; output_format is a query parameter. MP3 plays as a voice note
# in Telegram.

log = logging.getLogger("home_butler.inputs")

API_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
OUTPUT_FORMAT = "mp3_44100_64"  # small files; Telegram shows MP3 as a voice note
TIMEOUT_S = 60.0
SPEAK_LIMIT = 1000  # longer answers are sent as text only, to keep the cost down


# --------------------------------------------------
# 1. THE SPEAKER
# --------------------------------------------------


def make_speaker(settings):
    # Returns an async function: await speak(text) -> MP3 bytes.
    # The voice (and the model, if set) come from .env; ElevenLabs picks its own default
    # model when ELEVENLABS_MODEL is empty.
    if settings.elevenlabs_api_key is None or not settings.elevenlabs_api_key.get_secret_value():
        raise AgentNotReadyError("Set ELEVENLABS_API_KEY in .env for spoken replies")
    if not settings.elevenlabs_voice_id:
        raise AgentNotReadyError("Set ELEVENLABS_VOICE_ID in .env for spoken replies")

    client = httpx2.AsyncClient(timeout=TIMEOUT_S)
    key = settings.elevenlabs_api_key.get_secret_value()
    voice_id = settings.elevenlabs_voice_id
    model = settings.elevenlabs_model or None

    async def speak(text):
        return await speak_with(client, key, voice_id, model, text)

    return speak


async def speak_with(client, key, voice_id, model, text):
    body = {"text": text}
    if model:
        body["model_id"] = model

    try:
        response = await client.post(
            API_URL.format(voice_id=voice_id),
            params={"output_format": OUTPUT_FORMAT},
            headers={"xi-api-key": key},
            json=body,
        )
    except httpx2.HTTPError as exc:
        log.warning("ElevenLabs could not be reached: %s", type(exc).__name__)
        raise AgentUnavailableError("The voice reply could not be made just now") from exc

    status = response.status_code
    if status in (401, 403):
        raise AgentNotReadyError("ElevenLabs refused the key in ELEVENLABS_API_KEY")
    if status == 404:
        raise AgentNotReadyError("ElevenLabs does not know ELEVENLABS_VOICE_ID or the model")
    if status == 429:
        raise AgentBusyError("ElevenLabs is busy or out of credits; try again later")
    if status == 422 or status == 400:
        raise ValueError("ElevenLabs could not speak that text")
    if status != 200:
        log.warning("ElevenLabs answered %s", status)
        raise AgentUnavailableError("The voice reply could not be made just now")
    return response.content
