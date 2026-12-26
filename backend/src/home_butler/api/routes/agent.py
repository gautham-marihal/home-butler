from fastapi import APIRouter

from home_butler.agent import confirmations
from home_butler.agent.conversation import get_conversation, run_turn
from home_butler.api.deps import (
    AgentLocksDep,
    AgentModelDep,
    NowDep,
    SessionDep,
    SwiggyDep,
    ZeptoDep,
)
from home_butler.api.routes.swiggy import checkout_out
from home_butler.api.schemas import (
    AgentConfirmOut,
    AgentConversationOut,
    AgentMessageIn,
    AgentMessageOut,
    AgentProposalOut,
    AgentReplyOut,
    ZeptoOrderOut,
)
from home_butler.core.money import to_rupees
from home_butler.db.models import AgentItemKind

# Talking to the agent, and the household's Confirm or Decline on orders it proposes

router = APIRouter(tags=["agent"])

# Only these items are shown in the conversation (not tool calls or notes)
SHOWN = (AgentItemKind.USER, AgentItemKind.ASSISTANT)


# --------------------------------------------------
# 1. MESSAGES
# --------------------------------------------------


@router.post("/households/{household_id}/agent/messages")
async def send_message(
    household_id: int,
    body: AgentMessageIn,
    session: SessionDep,
    now: NowDep,
    swiggy: SwiggyDep,
    zepto: ZeptoDep,
    model: AgentModelDep,
    locks: AgentLocksDep,
) -> AgentReplyOut:
    turn = await run_turn(
        session,
        model,
        {"swiggy": swiggy, "zepto": zepto},
        locks,
        household_id=household_id,
        text=body.text,
        conversation_id=body.conversation_id,
        now=now,
    )
    return AgentReplyOut(
        conversation_id=turn["conversation"].id,
        reply=turn["reply"],
        cut_short=turn["cut_short"],
        proposals=[AgentProposalOut.model_validate(p) for p in turn["proposals"]],
    )


@router.get("/households/{household_id}/agent/conversations/{conversation_id}")
def read_conversation(
    household_id: int, conversation_id: int, session: SessionDep
) -> AgentConversationOut:
    conversation = get_conversation(session, household_id, conversation_id)

    messages = []
    for item in conversation.items:
        if item.kind in SHOWN and item.text:
            messages.append(
                AgentMessageOut(role=item.kind, text=item.text, created_at=item.created_at)
            )

    proposals = []
    for p in confirmations.pending(session, conversation.id):
        proposals.append(AgentProposalOut.model_validate(p))

    return AgentConversationOut(
        id=conversation.id,
        created_at=conversation.created_at,
        messages=messages,
        proposals=proposals,
    )


# --------------------------------------------------
# 2. CONFIRM OR DECLINE A PROPOSED ORDER
# --------------------------------------------------


@router.post("/households/{household_id}/agent/proposals/{proposal_id}/confirm")
async def confirm_proposal(
    household_id: int,
    proposal_id: int,
    session: SessionDep,
    now: NowDep,
    swiggy: SwiggyDep,
    zepto: ZeptoDep,
) -> AgentConfirmOut:
    # The household's own tap: places the proposed order through the store's guarded checkout
    gateways = {"swiggy": swiggy, "zepto": zepto}
    proposal, outcome = await confirmations.confirm(
        session, gateways, household_id, proposal_id, now=now
    )
    out = AgentConfirmOut(proposal=AgentProposalOut.model_validate(proposal))
    if proposal.store == "zepto":
        out.zepto_order = zepto_order_out(outcome["checkout"], outcome["message"])
    else:
        out.checkout = checkout_out(outcome["checkout"], outcome["message"])
    return out


def zepto_order_out(order, message=None):
    total = None
    if order.items_paise is not None:
        total = to_rupees(order.items_paise)
    return ZeptoOrderOut(
        id=order.id,
        status=order.status,
        items_total=total,
        order_ref=order.order_ref,
        message=message or order.message,
    )


@router.post("/households/{household_id}/agent/proposals/{proposal_id}/decline")
def decline_proposal(
    household_id: int, proposal_id: int, session: SessionDep, now: NowDep
) -> AgentProposalOut:
    proposal = confirmations.decline(session, household_id, proposal_id, now=now)
    return AgentProposalOut.model_validate(proposal)
