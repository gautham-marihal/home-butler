import base64
import json
import logging
from datetime import date
from decimal import Decimal

import openai
from openai import AsyncOpenAI

from home_butler.agent.model import AgentBusyError, AgentNotReadyError, AgentUnavailableError
from home_butler.core.money import to_paise

# Photos of the fridge, a shelf or a shop bill, read by the agent's model (OpenAI vision).
# The model only reads: it returns a list in a fixed JSON shape, which is checked here.
# Nothing is saved until someone in the household taps Save (see readings.py).

log = logging.getLogger("home_butler.inputs")

TIMEOUT_S = 120.0
MAX_BYTES = 20 * 1024 * 1024  # Telegram lets bots download files up to 20 MB
MAX_LINES = 60
NAME_LENGTH = 200
UNITS = ["g", "kg", "ml", "l", "pc"]

PROMPT = """You read photos for a home grocery assistant in India.
First decide what the photo shows:
- "shelf": a fridge, shelf, kitchen counter or storage. List each food or grocery you can
  clearly see, with your best estimate of how much is there now (e.g. 1.5 l of milk in a
  2 l bottle that is three quarters full). amount is null when you cannot tell.
- "bill": a shop bill or receipt. List each line as printed: the item, the quantity bought
  if printed, and the line price in rupees. Also the store name, the date (YYYY-MM-DD) and
  the bill total, or null when not printed.
- "unclear": anything else, or too blurry to read. Then lines is empty.
Only list what is really there; never guess things you cannot see.
When a thing is one of the household's items below, use exactly that name.
Units: g, kg, ml, l or pc (pieces).
Household's items: {names}
{hint}"""

LINE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "amount", "unit", "price"],
    "properties": {
        "name": {"type": "string"},
        "amount": {"type": ["number", "null"]},
        "unit": {"anyOf": [{"type": "string", "enum": UNITS}, {"type": "null"}]},
        "price": {"type": ["number", "null"], "description": "line price in rupees"},
    },
}
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind", "store", "bought_on", "total", "lines"],
    "properties": {
        "kind": {"type": "string", "enum": ["shelf", "bill", "unclear"]},
        "store": {"type": ["string", "null"]},
        "bought_on": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
        "total": {"type": ["number", "null"], "description": "bill total in rupees"},
        "lines": {"type": "array", "items": LINE_SCHEMA},
    },
}


# --------------------------------------------------
# 1. THE PHOTO READER
# --------------------------------------------------


def make_photo_reader(settings):
    # Returns an async function: await read(images, item_names, hint) -> reading.
    # images is a list of (bytes, mime type). Uses the agent's model from AGENT_MODEL.
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
        raise AgentNotReadyError("Set OPENAI_API_KEY in .env to read photos")
    if not settings.agent_model:
        raise AgentNotReadyError("Set AGENT_MODEL in .env to read photos")

    client = AsyncOpenAI(api_key=settings.openai_api_key.get_secret_value(), timeout=TIMEOUT_S)
    model = settings.agent_model

    async def read(images, item_names, hint=""):
        return await read_with(client, model, images, item_names, hint)

    return read


async def read_with(client, model, images, item_names, hint=""):
    content = [
        {
            "type": "input_text",
            "text": PROMPT.format(
                names=", ".join(item_names) or "none yet",
                hint=f"The household says: {hint}" if hint else "",
            ),
        }
    ]
    for data, mime in images:
        if len(data) > MAX_BYTES:
            raise ValueError("That photo is too big; send a smaller one")
        encoded = base64.b64encode(data).decode()
        content.append({"type": "input_image", "image_url": f"data:{mime};base64,{encoded}"})

    try:
        response = await client.responses.create(
            model=model,
            input=[{"role": "user", "content": content}],
            text={
                "format": {
                    "type": "json_schema",
                    "name": "photo_reading",
                    "schema": SCHEMA,
                    "strict": True,
                }
            },
            store=False,
        )
    except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
        raise AgentNotReadyError("OpenAI refused the API key in OPENAI_API_KEY") from exc
    except openai.NotFoundError as exc:
        raise AgentNotReadyError(
            f"OpenAI does not offer the model {model!r}; check AGENT_MODEL"
        ) from exc
    except openai.BadRequestError as exc:
        log.info("Photo refused: %s", type(exc).__name__)
        raise ValueError(
            "I could not read that photo (the model in AGENT_MODEL may not read images)"
        ) from exc
    except openai.RateLimitError as exc:
        raise AgentBusyError("OpenAI is rate limiting us; try again shortly") from exc
    except openai.APIError as exc:
        log.warning("Photo reading failed: %s", type(exc).__name__)
        raise AgentUnavailableError("The photo could not be read just now") from exc

    if response.status != "completed":
        raise ValueError("I could not finish reading that photo; try again")
    try:
        data = json.loads(response.output_text)
    except json.JSONDecodeError as exc:
        raise ValueError("I could not read that photo; try again") from exc
    return clean_reading(data)


# --------------------------------------------------
# 2. CHECK WHAT THE MODEL READ
# --------------------------------------------------
# A reading is {"kind", "store", "bought_on", "total_paise", "lines"}; each line is
# {"name", "amount", "unit", "price_paise"}. Bad values become None; bad lines are dropped.


def clean_reading(data):
    if not isinstance(data, dict):
        data = {}
    kind = data.get("kind") if data.get("kind") in ("shelf", "bill") else "unclear"

    lines = []
    raw_lines = data.get("lines") if isinstance(data.get("lines"), list) else []
    for raw in raw_lines[:MAX_LINES]:
        line = clean_line(raw)
        if line is not None:
            lines.append(line)

    store = data.get("store")
    return {
        "kind": kind,
        "store": store.strip()[:100] if isinstance(store, str) and store.strip() else None,
        "bought_on": clean_date(data.get("bought_on")),
        "total_paise": paise(data.get("total")),
        "lines": lines,
    }


def clean_line(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
        return None
    name = raw["name"].strip()[:NAME_LENGTH]
    if not name:
        return None

    amount = number(raw.get("amount"))
    unit = raw.get("unit") if raw.get("unit") in UNITS else None
    if amount is None or amount <= 0 or unit is None:
        amount, unit = None, None
    return {"name": name, "amount": amount, "unit": unit, "price_paise": paise(raw.get("price"))}


def number(value):
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value


def paise(rupees):
    value = number(rupees)
    if value is None or value < 0:
        return None
    return to_paise(Decimal(str(value)))


def clean_date(text):
    if not isinstance(text, str):
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None
