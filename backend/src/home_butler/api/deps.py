from datetime import datetime
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from home_butler.core.clock import utc_now
from home_butler.core.config import get_settings
from home_butler.db.session import get_session
from home_butler.swiggy.gateway import SwiggyGateway


def get_now() -> datetime:
    """The current time, as a dependency so tests can fix it."""
    return utc_now()


@lru_cache
def get_swiggy() -> SwiggyGateway:
    """The way to Swiggy, as a dependency so tests can replace it."""
    return SwiggyGateway.from_settings(get_settings())


SessionDep = Annotated[Session, Depends(get_session)]
NowDep = Annotated[datetime, Depends(get_now)]
SwiggyDep = Annotated[SwiggyGateway, Depends(get_swiggy)]
