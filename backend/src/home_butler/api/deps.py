from datetime import datetime
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from home_butler.agent.openai_model import make_openai_model
from home_butler.core.clock import utc_now
from home_butler.core.config import get_settings
from home_butler.db.session import get_session
from home_butler.swiggy.gateway import SwiggyGateway, gateway_from_settings

# --------------------------------------------------
# 1. SHARED DEPENDENCIES (tests replace these)
# --------------------------------------------------


def get_now():
    # The current time, so tests can fix it
    return utc_now()


@lru_cache
def get_swiggy():
    # The way to Swiggy, shared by all requests
    return gateway_from_settings(get_settings())


@lru_cache
def get_agent_model():
    # The agent's model (OpenAI for now). Refuses with a clear message until it is set up.
    return make_openai_model(get_settings())


@lru_cache
def get_agent_locks():
    # One lock per conversation id, so a conversation answers one message at a time
    return {}


# --------------------------------------------------
# 2. TYPES FOR ROUTE PARAMETERS
# --------------------------------------------------

SessionDep = Annotated[Session, Depends(get_session)]
NowDep = Annotated[datetime, Depends(get_now)]
SwiggyDep = Annotated[SwiggyGateway, Depends(get_swiggy)]
AgentModelDep = Annotated[object, Depends(get_agent_model)]
AgentLocksDep = Annotated[dict, Depends(get_agent_locks)]
