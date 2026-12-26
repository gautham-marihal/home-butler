import anyio
import pytest

from home_butler.agent.conversation import run_turn
from home_butler.core.errors import ConflictError
from home_butler.db.models import AgentConversation
from home_butler.households.service import create_household
from tests.agent_fakes import FakeModel, say
from tests.conftest import NOW
from tests.swiggy_fakes import fake_swiggy

# The agent's turn rules that need two turns at once. Model steps are scripted test inputs.


class WaitingModel(FakeModel):
    # Takes its first step only when the test opens the gate
    def __init__(self, script):
        super().__init__(script)
        self.gate = anyio.Event()
        self.started = anyio.Event()

    async def step(self, instructions, history, tools):
        self.started.set()
        await self.gate.wait()
        return await super().step(instructions, history, tools)


@pytest.mark.anyio
async def test_one_turn_at_a_time(session_factory):
    with session_factory() as setup:
        hid = create_household(setup, "Test home").id
        conversation = AgentConversation(household_id=hid, provider="fake", created_at=NOW)
        setup.add(conversation)
        setup.commit()
        conversation_id = conversation.id

    model = WaitingModel([say("First answer.")])
    locks = {}
    gateways = {"swiggy": fake_swiggy()["gateway"], "zepto": None}
    replies = []

    async def turn(text):
        with session_factory() as session:
            result = await run_turn(
                session,
                model,
                gateways,
                locks,
                household_id=hid,
                text=text,
                conversation_id=conversation_id,
                now=NOW,
            )
            replies.append(result["reply"])

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(turn, "First")
        await model.started.wait()
        with pytest.raises(ConflictError, match="Still answering"):
            await turn("Second, too soon")
        model.gate.set()

    assert replies == ["First answer."]
