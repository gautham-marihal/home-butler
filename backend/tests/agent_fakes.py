import json

from home_butler.db.models import AgentItemKind

# A scripted stand-in for the agent's model, for tests only.
# Every step it takes is test input written in the test: which tools it calls with which
# arguments, and what it says. Nothing here comes from a real model.
#
# A script is a list of steps. Each step is one of:
#   say("text")                      the model answers the household
#   use([(name, arguments), ...])    the model calls tools; arguments may be a raw string
#   a function(history) -> step      decided from what the model was sent
#   an exception                     raised by the model call


# --------------------------------------------------
# 1. SCRIPT STEPS
# --------------------------------------------------


def say(text, cut_short=False):
    return {"say": text, "cut_short": cut_short}


def use(calls):
    return {"use": calls}


# --------------------------------------------------
# 2. THE FAKE MODEL
# --------------------------------------------------


class FakeModel:
    def __init__(self, script):
        self.script = list(script)
        self.provider = "fake"
        self.histories = []  # what each step was sent
        self.instructions = []
        self.ids = 0

    def user_item(self, text):
        payload = {"role": "user", "content": text}
        return {"kind": AgentItemKind.USER, "text": text, "payload": payload}

    def note_item(self, text):
        payload = {"role": "developer", "content": text}
        return {"kind": AgentItemKind.NOTE, "text": text, "payload": payload}

    def tool_output_item(self, call, output):
        payload = {"type": "function_call_output", "call_id": call["call_id"], "output": output}
        return {"kind": AgentItemKind.TOOL_OUTPUT, "text": None, "payload": payload}

    async def step(self, instructions, history, tools):
        assert tools, "the agent always offers its tools"
        self.histories.append([dict(item) for item in history])
        self.instructions.append(instructions)

        planned = self.script.pop(0)
        if isinstance(planned, Exception):
            raise planned
        if callable(planned):
            planned = planned(self.histories[-1])

        if "say" in planned:
            text = planned["say"]
            payload = {"type": "message", "text": text}
            item = {"kind": AgentItemKind.ASSISTANT, "text": text, "payload": payload}
            return {"items": [item], "calls": [], "text": text, "cut_short": planned["cut_short"]}

        step = {"items": [], "calls": [], "text": "", "cut_short": False}
        for name, arguments in planned["use"]:
            self.ids += 1
            if isinstance(arguments, str):
                raw = arguments
                parsed = None
            else:
                raw = json.dumps(arguments)
                parsed = arguments
            call_id = f"call-{self.ids}"
            payload = {"type": "function_call", "call_id": call_id, "name": name, "arguments": raw}
            step["items"].append(
                {"kind": AgentItemKind.TOOL_CALL, "text": name, "payload": payload}
            )
            step["calls"].append(
                {"call_id": call_id, "name": name, "arguments": parsed, "raw_arguments": raw}
            )
        return step


# --------------------------------------------------
# 3. READ WHAT THE TOOLS ANSWERED
# --------------------------------------------------


def outputs(history):
    # The tool results in a history, in order, as the model would read them
    found = []
    for item in history:
        if item.get("type") == "function_call_output":
            found.append(json.loads(item["output"]))
    return found


def last_output(history):
    return outputs(history)[-1]
