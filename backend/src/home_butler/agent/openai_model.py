import json
import logging

import openai
from openai import AsyncOpenAI

from home_butler.agent.model import AgentBusyError, AgentNotReadyError, AgentUnavailableError
from home_butler.db.models import AgentItemKind

# The agent's model on OpenAI's Responses API.
# Nothing is kept at OpenAI (store=False): our database keeps the conversation and sends it
# back each turn. Reasoning models need their reasoning items back between tool calls, so
# they come in encrypted form and are kept like any other item.

log = logging.getLogger("home_butler.agent")

PROVIDER = "openai"
TIMEOUT_S = 120.0


# --------------------------------------------------
# 1. THE OPENAI MODEL
# --------------------------------------------------


def make_openai_model(settings):
    # The model name comes from AGENT_MODEL in .env, never from the code
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
        raise AgentNotReadyError("Set OPENAI_API_KEY in .env to use the agent")
    if not settings.agent_model:
        raise AgentNotReadyError("Set AGENT_MODEL in .env to the OpenAI model to use")

    client = AsyncOpenAI(api_key=settings.openai_api_key.get_secret_value(), timeout=TIMEOUT_S)
    return OpenAIChatModel(client, settings.agent_model)


class OpenAIChatModel:
    provider = PROVIDER

    def __init__(self, client, model):
        self.client = client
        self.model = model

    # Items the app adds to the conversation

    def user_item(self, text):
        payload = {"role": "user", "content": text}
        return {"kind": AgentItemKind.USER, "text": text, "payload": payload}

    def note_item(self, text):
        # Something the app tells the model, not the household's words
        payload = {"role": "developer", "content": text}
        return {"kind": AgentItemKind.NOTE, "text": text, "payload": payload}

    def tool_output_item(self, call, output):
        payload = {"type": "function_call_output", "call_id": call["call_id"], "output": output}
        return {"kind": AgentItemKind.TOOL_OUTPUT, "text": None, "payload": payload}

    # One call to the model: it answers with text, tool calls, or both

    async def step(self, instructions, history, tools):
        functions = []
        for tool in tools:
            functions.append(
                {
                    "type": "function",
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": tool["parameters"],
                    "strict": True,
                }
            )

        try:
            response = await self.client.responses.create(
                model=self.model,
                instructions=instructions,
                input=list(history),  # stored items in OpenAI's own format, sent back as they came
                tools=functions,
                store=False,
                include=["reasoning.encrypted_content"],
                truncation="auto",  # very long chats drop their oldest items
            )
        except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
            raise AgentNotReadyError("OpenAI refused the API key in OPENAI_API_KEY") from exc
        except openai.NotFoundError as exc:
            raise AgentNotReadyError(
                f"OpenAI does not offer the model {self.model!r}; check AGENT_MODEL"
            ) from exc
        except openai.RateLimitError as exc:
            raise AgentBusyError("OpenAI is rate limiting the agent; try again shortly") from exc
        except openai.APIError as exc:
            log.warning("OpenAI call failed: %s", type(exc).__name__)
            raise AgentUnavailableError("The agent's model could not be reached") from exc

        return read_response(response)


# --------------------------------------------------
# 2. READ THE MODEL'S ANSWER
# --------------------------------------------------


def read_response(response):
    step = {"items": [], "calls": [], "text": "", "cut_short": response.status == "incomplete"}
    texts = []

    for output in response.output:
        payload = output.to_dict(mode="json")

        if output.type == "message":
            parts = []
            for content in output.content:
                if content.type == "output_text":
                    parts.append(content.text)
                elif content.type == "refusal":
                    parts.append(content.refusal)
                    step["cut_short"] = True
            text = "".join(parts)
            texts.append(text)
            step["items"].append(
                {"kind": AgentItemKind.ASSISTANT, "text": text, "payload": payload}
            )

        elif output.type == "function_call":
            try:
                arguments = json.loads(output.arguments)
            except json.JSONDecodeError:
                arguments = None
            if not isinstance(arguments, dict):
                arguments = None
            step["calls"].append(
                {
                    "call_id": output.call_id,
                    "name": output.name,
                    "arguments": arguments,
                    "raw_arguments": output.arguments,
                }
            )
            step["items"].append(
                {"kind": AgentItemKind.TOOL_CALL, "text": output.name, "payload": payload}
            )

        else:
            # Reasoning and anything newer: kept so the conversation can continue
            step["items"].append({"kind": AgentItemKind.OTHER, "text": None, "payload": payload})

    step["text"] = "\n\n".join(t for t in texts if t)
    return step
