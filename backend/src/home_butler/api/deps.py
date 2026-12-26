from datetime import datetime
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from home_butler.agent.openai_model import make_openai_model
from home_butler.core.clock import utc_now
from home_butler.core.config import get_settings
from home_butler.db.session import get_session
from home_butler.inputs.photos import make_photo_reader
from home_butler.inputs.speech import make_speaker
from home_butler.inputs.voice import make_transcriber
from home_butler.meals import photos
from home_butler.swiggy.gateway import SwiggyGateway, gateway_from_settings
from home_butler.zepto.gateway import ZeptoGateway
from home_butler.zepto.gateway import gateway_from_settings as zepto_gateway_from_settings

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
def get_zepto():
    # The way to Zepto, shared by all requests
    return zepto_gateway_from_settings(get_settings())


@lru_cache
def get_agent_model():
    # The agent's model (OpenAI for now). Refuses with a clear message until it is set up.
    return make_openai_model(get_settings())


@lru_cache
def get_transcriber():
    # Voice notes to text (OpenAI for now). Refuses with a clear message until it is set up.
    return make_transcriber(get_settings())


@lru_cache
def get_speaker():
    # Spoken replies (ElevenLabs). Refuses until it is set up; the bot then sends text only.
    return make_speaker(get_settings())


@lru_cache
def get_photo_reader():
    # Photos and video frames read by the agent's model. Refuses until it is set up.
    return make_photo_reader(get_settings())


def get_dish_photos():
    # Where dish photos come from (Unsplash, OpenAI pictures), from .env
    return photos.shared_sources()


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
ZeptoDep = Annotated[ZeptoGateway, Depends(get_zepto)]
AgentModelDep = Annotated[object, Depends(get_agent_model)]
AgentLocksDep = Annotated[dict, Depends(get_agent_locks)]
DishPhotosDep = Annotated[dict, Depends(get_dish_photos)]
