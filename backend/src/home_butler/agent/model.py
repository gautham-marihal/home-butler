from home_butler.core.errors import NotReadyError

# What the agent needs from a language model, whatever the provider.
# A model object has a `provider` name and four methods:
#   user_item(text), note_item(text), tool_output_item(call, output) and
#   await step(instructions=..., history=..., tools=...)
#
# The records it passes around are plain dicts:
#   item      {"kind", "text", "payload"}  payload is the provider's own format, sent back as is
#   tool call {"call_id", "name", "arguments", "raw_arguments"}  arguments is None if not JSON
#   step      {"items", "calls", "text", "cut_short"}  one call to the model
#   tool      {"name", "description", "parameters", ...}  parameters is a strict JSON schema


# --------------------------------------------------
# 1. MODEL ERRORS
# --------------------------------------------------


class AgentNotReadyError(NotReadyError):
    # The agent is not set up: no key, no model, or the key was refused
    pass


class AgentUnavailableError(Exception):
    # The model provider could not be reached or failed; nothing was changed
    pass


class AgentBusyError(Exception):
    # The model provider is rate limiting us
    pass
