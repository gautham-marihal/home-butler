import logging

import openai
from openai import AsyncOpenAI

from home_butler.agent.model import AgentBusyError, AgentNotReadyError, AgentUnavailableError

# Voice notes to text with OpenAI's transcription API. The words then go to the agent like
# a typed message. The audio is sent once and not kept by us.

log = logging.getLogger("home_butler.inputs")

TIMEOUT_S = 120.0
MAX_BYTES = 20 * 1024 * 1024  # Telegram lets bots download files up to 20 MB


# --------------------------------------------------
# 1. THE TRANSCRIBER
# --------------------------------------------------


def make_transcriber(settings):
    # Returns an async function: await transcribe(audio_bytes, filename) -> text.
    # The model comes from TRANSCRIBE_MODEL in .env, never from the code.
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
        raise AgentNotReadyError("Set OPENAI_API_KEY in .env to understand voice notes")
    if not settings.transcribe_model:
        raise AgentNotReadyError("Set TRANSCRIBE_MODEL in .env to understand voice notes")

    client = AsyncOpenAI(api_key=settings.openai_api_key.get_secret_value(), timeout=TIMEOUT_S)
    model = settings.transcribe_model

    async def transcribe(audio, filename):
        return await transcribe_with(client, model, audio, filename)

    return transcribe


async def transcribe_with(client, model, audio, filename):
    if len(audio) > MAX_BYTES:
        raise ValueError("That voice note is too long; send a shorter one")

    try:
        result = await client.audio.transcriptions.create(model=model, file=(filename, audio))
    except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
        raise AgentNotReadyError("OpenAI refused the API key in OPENAI_API_KEY") from exc
    except openai.NotFoundError as exc:
        raise AgentNotReadyError(
            f"OpenAI does not offer the model {model!r}; check TRANSCRIBE_MODEL"
        ) from exc
    except openai.BadRequestError as exc:
        log.info("Transcription refused the audio: %s", type(exc).__name__)
        raise ValueError("I could not read that audio; try recording it again") from exc
    except openai.RateLimitError as exc:
        raise AgentBusyError("OpenAI is rate limiting us; try again shortly") from exc
    except openai.APIError as exc:
        log.warning("Transcription failed: %s", type(exc).__name__)
        raise AgentUnavailableError("The voice note could not be turned into text") from exc

    # The JSON answer has .text; the plain-text answer is the text itself
    text = result if isinstance(result, str) else result.text
    return text.strip()
