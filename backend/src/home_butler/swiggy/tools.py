"""Calling Swiggy's MCP tools: reading results, sorting failures, and when to try again.

Rules from Swiggy's docs (Read tool results, Error codes, Ship to production):
- data comes from `structuredContent`; a failure is `isError` or `success: false`;
- reads and cart updates may be retried with backoff (at most 30 s in all), 429 waits for
  `Retry-After`, and a 401 is answered by refreshing the login once;
- `checkout` is never retried: the server does not de-duplicate it.
"""

import json
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from http import HTTPStatus
from types import TracebackType
from typing import Any, Protocol, Self

import anyio
import httpx2
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp_types import CallToolResult

log = logging.getLogger("home_butler.swiggy")

# Safe to send again with the same arguments (reads, absolute cart state, idempotent confirm).
RETRY_SAFE = frozenset(
    {
        "get_addresses",
        "search_products",
        "your_go_to_items",
        "get_cart",
        "update_cart",
        "clear_cart",
        "get_payment_options",
        "check_payment_status",
        "confirm_order",
        "get_orders",
        "get_delivery_status",
        "track_order",
    }
)
MAX_ATTEMPTS = 4
RETRY_BUDGET_S = 30.0
READ_TIMEOUT_S = 60.0  # check_payment_status holds the request for about 19 s


class SwiggyError(Exception):
    def __init__(self, message: str, *, report_id: str | None = None) -> None:
        super().__init__(message)
        self.report_id = report_id  # give this to Swiggy support


class SwiggyToolError(SwiggyError):
    """Swiggy answered and said no (out of stock, below the minimum order, bad input)."""


class SwiggyAuthError(SwiggyError):
    """The Swiggy login has expired or was revoked."""


class SwiggyRateLimitError(SwiggyError):
    def __init__(self, message: str, *, retry_after: float | None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class SwiggyUnavailableError(SwiggyError):
    """No usable answer: a timeout, a network failure or a server error."""


@dataclass(frozen=True)
class ToolResult:
    data: Any
    message: str | None  # Swiggy's own words for people, e.g. the order-placed message


def _failed(payload: Any) -> bool:
    return isinstance(payload, dict) and payload.get("success") is False


def _error_of(payload: Any) -> tuple[str | None, str | None]:
    if not isinstance(payload, dict):
        return None, None
    error = payload.get("error")
    report = payload.get("reportId")
    if isinstance(error, dict):
        report = error.get("reportId", report)
        message = error.get("message")
        return (str(message) if message else None), (str(report) if report else None)
    return (str(error) if error else None), (str(report) if report else None)


def read_tool_result(result: CallToolResult) -> ToolResult:
    """The tool's data, or SwiggyToolError with Swiggy's message (see 'Read tool results')."""
    text = next((block.text for block in result.content if block.type == "text"), None)
    envelope: Any = None
    if text:
        try:
            envelope = json.loads(text)
        except json.JSONDecodeError:
            envelope = None  # a summary for people, not data
    structured = result.structured_content

    if result.is_error or _failed(structured) or _failed(envelope):
        message, report = _error_of(structured)
        if message is None:
            message, report = _error_of(envelope)
        raise SwiggyToolError(message or text or "Swiggy refused the request", report_id=report)

    if isinstance(structured, dict) and "success" in structured and "data" in structured:
        return ToolResult(structured["data"], structured.get("message") or text)
    if structured:
        return ToolResult(structured, text)
    if isinstance(envelope, dict):
        siblings = {k: v for k, v in envelope.items() if k not in {"success", "message", "data"}}
        message = envelope.get("message")
        if "data" not in envelope:
            return ToolResult(siblings, message)
        data = envelope["data"]
        return ToolResult({**siblings, **data} if isinstance(data, dict) else data, message)
    raise SwiggyUnavailableError("Swiggy's answer had no data in it")


class ToolSession(Protocol):
    async def call(self, name: str, arguments: dict[str, Any]) -> ToolResult: ...


# Opens a tool session for an access token.
Opener = Callable[[str], AbstractAsyncContextManager[ToolSession]]


class _LastResponse:
    """Keeps the HTTP status of the latest answer: the SDK turns 401 and 429 into plain errors."""

    def __init__(self) -> None:
        self.status: int | None = None
        self.retry_after: float | None = None

    def clear(self) -> None:
        self.status = None
        self.retry_after = None

    async def record(self, response: httpx2.Response) -> None:
        self.status = response.status_code
        header = response.headers.get("Retry-After")
        try:
            self.retry_after = float(header) if header else None
        except ValueError:
            self.retry_after = None


AUTH_STATUSES = {401, 403, 419}  # 419: Swiggy session revoked
AUTH_RPC_CODES = {-32001, -32003}
RATE_LIMITED_RPC_CODE = -32000


def classify(exc: MCPError, status: int | None, retry_after: float | None) -> SwiggyError:
    if status in AUTH_STATUSES or exc.code in AUTH_RPC_CODES:
        return SwiggyAuthError("The Swiggy login has expired; log in again")
    if status == HTTPStatus.TOO_MANY_REQUESTS or (
        status is None and exc.code == RATE_LIMITED_RPC_CODE
    ):
        return SwiggyRateLimitError("Swiggy asked us to slow down", retry_after=retry_after)
    if status == HTTPStatus.BAD_REQUEST:
        return SwiggyToolError(exc.message or "Swiggy did not accept the request")
    return SwiggyUnavailableError(f"Swiggy did not answer properly ({status or exc.code})")


class McpToolSession:
    def __init__(self, client: Client, last: _LastResponse | None = None) -> None:
        self._client = client
        self._last = last or _LastResponse()

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        self._last.clear()
        try:
            result = await self._client.call_tool(name, arguments)
        except MCPError as exc:
            raise classify(exc, self._last.status, self._last.retry_after) from exc
        except httpx2.HTTPError as exc:
            raise SwiggyUnavailableError(f"Could not reach Swiggy: {type(exc).__name__}") from exc
        return read_tool_result(result)


@asynccontextmanager
async def open_mcp_session(url: str, access_token: str) -> AsyncIterator[ToolSession]:
    """One MCP session over Streamable HTTP for one user action (Swiggy: never one per call)."""
    last = _LastResponse()
    http = httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=httpx2.Timeout(30.0, read=READ_TIMEOUT_S),
        event_hooks={"response": [last.record]},
    )
    transport = streamable_http_client(url, http_client=http)
    try:
        async with http, Client(transport, mode="legacy") as client:
            yield McpToolSession(client, last)
    except BaseExceptionGroup as group:
        # The transport's task group wraps errors, ours included; hand back the single one.
        leaves = _leaves(group)
        if len(leaves) != 1:
            raise
        if isinstance(leaves[0], MCPError):
            raise classify(leaves[0], last.status, last.retry_after) from leaves[0]
        raise leaves[0] from None
    except MCPError as exc:  # the handshake itself failed
        raise classify(exc, last.status, last.retry_after) from exc


def _leaves(group: BaseExceptionGroup[BaseException]) -> list[BaseException]:
    found: list[BaseException] = []
    for exc in group.exceptions:
        found.extend(_leaves(exc) if isinstance(exc, BaseExceptionGroup) else [exc])
    return found


class TokenSource(Protocol):
    async def current(self) -> str:
        """A valid access token, refreshed first when it is about to expire."""
        ...

    async def renewed(self) -> str:
        """A new access token after Swiggy refused the current one."""
        ...


class Instamart:
    """A connection to Swiggy Instamart for one household and one user action."""

    def __init__(
        self,
        opener: Opener,
        tokens: TokenSource,
        *,
        sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._opener = opener
        self._tokens = tokens
        self._sleep = sleep
        self._clock = clock
        self._stack: AsyncExitStack | None = None
        self._session: ToolSession | None = None

    async def __aenter__(self) -> Self:
        await self._open(await self._tokens.current())
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        # The work is done (an order may be placed) or has its own error: a connection that
        # breaks while closing must not replace either.
        try:
            await self._close()
        except Exception:
            log.warning("Swiggy connection did not close cleanly", exc_info=True)

    async def _open(self, token: str) -> None:
        self._stack = AsyncExitStack()
        try:
            self._session = await self._stack.enter_async_context(self._opener(token))
        except BaseException:
            await self._close()
            raise

    async def _close(self) -> None:
        stack, self._stack, self._session = self._stack, None, None
        if stack is not None:
            await stack.aclose()

    async def _invoke(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        if self._session is None:
            raise RuntimeError("Use Instamart inside 'async with'")
        started = time.perf_counter()
        outcome = "ok"
        try:
            return await self._session.call(name, arguments)
        except SwiggyError as exc:
            outcome = type(exc).__name__
            raise
        finally:
            # Tool name and timing only: arguments and answers are personal data.
            log.info("swiggy %s %s %.0fms", name, outcome, (time.perf_counter() - started) * 1000)

    async def call(self, name: str, arguments: dict[str, Any] | None = None) -> ToolResult:
        """Call a retry-safe tool, with Swiggy's backoff, rate-limit and login rules."""
        if name not in RETRY_SAFE:
            raise ValueError(f"{name} is not safe to retry; use call_once")
        args = arguments or {}
        started = self._clock()
        attempt = 0
        renewed = False
        while True:
            try:
                return await self._invoke(name, args)
            except SwiggyAuthError:
                if renewed:
                    raise
                renewed = True
                await self._close()
                await self._open(await self._tokens.renewed())
                continue
            except SwiggyRateLimitError as exc:
                wait = exc.retry_after if exc.retry_after is not None else self._backoff(attempt)
                error: SwiggyError = exc
            except SwiggyUnavailableError as exc:
                wait = self._backoff(attempt)
                error = exc
            attempt += 1
            if attempt >= MAX_ATTEMPTS or self._clock() - started + wait > RETRY_BUDGET_S:
                raise error
            await self._sleep(wait)

    async def call_once(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        """Call a tool exactly once: for `checkout`, where a second call can order twice."""
        return await self._invoke(name, arguments)

    @staticmethod
    def _backoff(attempt: int) -> float:
        base = 0.5 * 2.0**attempt  # 0.5, 1, 2, 4 s
        return base + random.random() * base * 0.3  # jitter
