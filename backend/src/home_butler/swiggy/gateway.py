from functools import partial

import anyio
import httpx2

from home_butler.core.errors import NotReadyError
from home_butler.swiggy import oauth
from home_butler.swiggy.tools import open_mcp_session

# --------------------------------------------------
# 1. EVERYTHING THAT REACHES SWIGGY
# --------------------------------------------------
# The API hands one gateway to the services. Tests build one with fakes instead.


class SwiggyGateway:
    def __init__(self, mcp_url, redirect_uri, encryption_key, opener, http_factory):
        self.mcp_url = mcp_url
        self.redirect_uri = redirect_uri
        self.encryption_key = encryption_key
        self.opener = opener  # opener(token) opens an MCP tool session
        self.http_factory = http_factory  # http_factory() makes an httpx2 client
        self.login_server = None
        self.refresh_locks = {}

    def require_redirect_uri(self):
        if not self.redirect_uri:
            raise NotReadyError("Set SWIGGY_OAUTH_REDIRECT_URI in .env before connecting Swiggy")
        return self.redirect_uri

    async def auth_server(self, http):
        # Swiggy's login endpoints, discovered once per process
        if self.login_server is None:
            self.login_server = await oauth.discover(http, self.mcp_url)
        return self.login_server

    def refresh_lock(self, household_id):
        # One login renewal at a time per household: Swiggy's refresh tokens work only once.
        # The app runs as one process, so a lock in memory is enough.
        if household_id not in self.refresh_locks:
            self.refresh_locks[household_id] = anyio.Lock()
        return self.refresh_locks[household_id]


def gateway_from_settings(settings):
    key = settings.token_encryption_key
    return SwiggyGateway(
        mcp_url=settings.swiggy_mcp_url,
        redirect_uri=settings.swiggy_oauth_redirect_uri,
        encryption_key=key.get_secret_value() if key else None,
        opener=partial(open_mcp_session, settings.swiggy_mcp_url),
        http_factory=lambda: httpx2.AsyncClient(timeout=20.0),
    )
