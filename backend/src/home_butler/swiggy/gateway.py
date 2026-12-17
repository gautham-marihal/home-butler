"""Everything that reaches Swiggy, in one object the API hands to the services.

Tests replace it with fakes; the app builds one from settings.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial

import anyio
import httpx2

from home_butler.core.config import Settings
from home_butler.core.errors import NotReadyError
from home_butler.swiggy import oauth
from home_butler.swiggy.crypto import TokenCipher
from home_butler.swiggy.tools import Opener, open_mcp_session


@dataclass
class SwiggyGateway:
    mcp_url: str
    redirect_uri: str | None
    encryption_key: str | None
    opener: Opener
    http_factory: Callable[[], httpx2.AsyncClient]
    _auth_server: oauth.AuthServer | None = field(default=None, init=False)
    _refresh_locks: dict[int, anyio.Lock] = field(default_factory=dict, init=False)

    @classmethod
    def from_settings(cls, settings: Settings) -> "SwiggyGateway":
        key = settings.token_encryption_key
        return cls(
            mcp_url=settings.swiggy_mcp_url,
            redirect_uri=settings.swiggy_oauth_redirect_uri,
            encryption_key=key.get_secret_value() if key else None,
            opener=partial(open_mcp_session, settings.swiggy_mcp_url),
            http_factory=lambda: httpx2.AsyncClient(timeout=20.0),
        )

    def cipher(self) -> TokenCipher:
        return TokenCipher(self.encryption_key)

    def require_redirect_uri(self) -> str:
        if not self.redirect_uri:
            raise NotReadyError("Set SWIGGY_OAUTH_REDIRECT_URI in .env before connecting Swiggy")
        return self.redirect_uri

    async def auth_server(self, http: httpx2.AsyncClient) -> oauth.AuthServer:
        """Swiggy's login endpoints, discovered once per process."""
        if self._auth_server is None:
            self._auth_server = await oauth.discover(http, self.mcp_url)
        return self._auth_server

    def refresh_lock(self, household_id: int) -> anyio.Lock:
        """One login renewal at a time per household: Swiggy's refresh tokens work only once.

        The app runs as one process, so a lock in memory is enough.
        """
        return self._refresh_locks.setdefault(household_id, anyio.Lock())
