import json
import logging
import random
import time
from contextlib import AsyncExitStack, asynccontextmanager

import anyio
import httpx2
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client

# Calling Zepto's MCP tools. Rules (Zepto's tool descriptions and MCP practice):
# - a failure is isError (or success: false); data is structuredContent or JSON text
# - reads and cart updates may be retried with backoff (30 s in all at most), a 429 waits
#   for Retry-After, and a 401 is answered by refreshing the login once
# - placing an order is never retried: a second call could order twice

log = logging.getLogger("home_butler.zepto")

# Safe to send again with the same arguments (reads, store choice, absolute cart state)
RETRY_SAFE = {
    "get_user_details",
    "list_saved_addresses",
    "select_saved_address",
    "get_past_order_items",
    "search_products",
    "search_multiple_products",
    "get_product_details",
    "view_cart",
    "update_cart",
    "get_payment_methods",
    "list_order_history",
    "get_order_detail",
}
MAX_ATTEMPTS = 4
RETRY_BUDGET_S = 30.0
READ_TIMEOUT_S = 60.0

AUTH_STATUSES = {401}
# 403: the login is valid but Zepto refuses the request. A new login does not help.
FORBIDDEN_STATUS = 403
FORBIDDEN_MESSAGE = (
    "Zepto is refusing Pantrio's requests for this account right now (403 Forbidden). "
    "Your Zepto login is fine, so logging in again will not help"
)


# --------------------------------------------------
# 1. ERRORS
# --------------------------------------------------


class ZeptoError(Exception):
    pass


class ZeptoToolError(ZeptoError):
    # Zepto answered and said no (out of stock, not serviceable, bad input)
    pass


class ZeptoAuthError(ZeptoError):
    # The Zepto login has expired or was revoked
    pass


class ZeptoForbiddenError(ZeptoError):
    # Zepto accepted the login but refuses the request: only Zepto can change that
    pass


class ZeptoRateLimitError(ZeptoError):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class ZeptoUnavailableError(ZeptoError):
    # No usable answer: a timeout, a network failure or a server error
    pass


def classify(exc, status, retry_after):
    # Turn an MCP error (and the HTTP status we saw) into one of our errors
    if status == FORBIDDEN_STATUS:
        return ZeptoForbiddenError(FORBIDDEN_MESSAGE)
    if status in AUTH_STATUSES:
        return ZeptoAuthError("The Zepto login has expired; log in again")
    if status == 429:
        return ZeptoRateLimitError("Zepto asked us to slow down", retry_after=retry_after)
    if status == 400:
        return ZeptoToolError(short(exc.message) or "Zepto did not accept the request")
    return ZeptoUnavailableError(f"Zepto did not answer properly ({status or exc.code})")


# --------------------------------------------------
# 2. READ A TOOL RESULT
# --------------------------------------------------


def is_failure(payload):
    return isinstance(payload, dict) and payload.get("success") is False


ERROR_LENGTH = 300  # Zepto's reasons go to the household and the assistant: kept short


def short(text):
    # Zepto's words on one line, cut to ERROR_LENGTH; None when empty
    words = " ".join(str(text or "").split())
    if len(words) > ERROR_LENGTH:
        words = words[: ERROR_LENGTH - 1].rstrip() + "…"
    return words or None


def error_message(payload):
    # Zepto's error message, when the payload has one
    if not isinstance(payload, dict):
        return None
    error = payload.get("error") or payload.get("message")
    if isinstance(error, dict):
        error = error.get("message")
    return str(error) if error else None


def read_tool_result(result):
    # {"data": ..., "message": ...}, or ZeptoToolError with Zepto's reason.
    # "data" is the structured answer (or JSON text); "message" is text that is not JSON.
    text = None
    for block in result.content:
        if block.type == "text":
            text = block.text
            break

    parsed = None
    if text:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None  # words for people, not data
    structured = result.structured_content

    if result.is_error or is_failure(structured) or is_failure(parsed):
        message = error_message(structured) or error_message(parsed) or text
        raise ZeptoToolError(short(message) or "Zepto refused the request")

    # Some tools (get_past_order_items, get_user_details) answer in words only:
    # then "data" is None and "message" holds the words
    data = structured if structured else parsed
    if data is None and not text:
        raise ZeptoUnavailableError("Zepto's answer was empty")
    return {"data": data, "message": text if parsed is None else None}


# --------------------------------------------------
# 3. ONE MCP SESSION OVER HTTP
# --------------------------------------------------


class LastResponse:
    # httpx2 response hook: keeps the HTTP status of the latest answer,
    # because the MCP SDK turns 401 and 429 into plain errors
    def __init__(self):
        self.status = None
        self.retry_after = None

    def clear(self):
        self.status = None
        self.retry_after = None

    async def record(self, response):
        self.status = response.status_code
        header = response.headers.get("Retry-After")
        try:
            self.retry_after = float(header) if header else None
        except ValueError:
            self.retry_after = None


class McpToolSession:
    # Wraps the MCP client: calls a tool and reads its result
    def __init__(self, client, last=None):
        self.client = client
        self.last = last or LastResponse()

    async def call(self, name, arguments):
        self.last.clear()
        try:
            result = await self.client.call_tool(name, arguments)
        except MCPError as exc:
            raise classify(exc, self.last.status, self.last.retry_after) from exc
        except httpx2.HTTPError as exc:
            raise ZeptoUnavailableError(f"Could not reach Zepto: {type(exc).__name__}") from exc
        return read_tool_result(result)


def leaf_errors(group):
    # All errors inside an exception group, nested groups included
    found = []
    for exc in group.exceptions:
        if isinstance(exc, BaseExceptionGroup):
            found.extend(leaf_errors(exc))
        else:
            found.append(exc)
    return found


@asynccontextmanager
async def open_mcp_session(url, access_token):
    # One MCP session over Streamable HTTP for one user action. Zepto keeps the chosen
    # store per session, so each action chooses the address first (see accounts.shop).
    last = LastResponse()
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
        # The transport's task group wraps errors, ours included: hand back the single one
        leaves = leaf_errors(group)
        if len(leaves) != 1:
            raise
        if isinstance(leaves[0], MCPError):
            raise classify(leaves[0], last.status, last.retry_after) from leaves[0]
        raise leaves[0] from None
    except MCPError as exc:  # the handshake itself failed
        raise classify(exc, last.status, last.retry_after) from exc


# --------------------------------------------------
# 4. ZEPTO CONNECTION WITH RETRIES
# --------------------------------------------------


def backoff(attempt):
    base = 0.5 * 2.0**attempt  # 0.5, 1, 2, 4 s
    return base + random.random() * base * 0.3  # jitter


class ZeptoConnection:
    # A connection to Zepto for one household and one user action.
    # opener(token) opens a tool session; get_token() and renew_token() give access tokens.
    # on_open(connection), when given, runs on every session opened (also after a renewed
    # login), e.g. to choose the store again: Zepto keeps it per session.
    def __init__(
        self,
        opener,
        get_token,
        renew_token,
        on_open=None,
        sleep=anyio.sleep,
        clock=time.monotonic,
    ):
        self.opener = opener
        self.get_token = get_token
        self.renew_token = renew_token
        self.on_open = on_open
        self.sleep = sleep
        self.clock = clock
        self.stack = None
        self.session = None

    async def __aenter__(self):
        await self.open(await self.get_token())
        return self

    async def __aexit__(self, exc_type, exc, tb):
        # The work is done (an order may be placed) or has its own error:
        # a connection that breaks while closing must not replace either
        try:
            await self.close()
        except Exception:
            log.warning("Zepto connection did not close cleanly", exc_info=True)

    async def open(self, token):
        self.stack = AsyncExitStack()
        try:
            self.session = await self.stack.enter_async_context(self.opener(token))
            if self.on_open is not None:
                await self.on_open(self)
        except BaseException:
            await self.close()
            raise

    async def close(self):
        stack = self.stack
        self.stack = None
        self.session = None
        if stack is not None:
            await stack.aclose()

    async def invoke(self, name, arguments):
        if self.session is None:
            raise RuntimeError("Use ZeptoConnection inside 'async with'")
        started = time.perf_counter()
        outcome = "ok"
        try:
            return await self.session.call(name, arguments)
        except ZeptoError as exc:
            outcome = type(exc).__name__
            raise
        finally:
            # Tool name and timing only: arguments and answers are personal data
            log.info("zepto %s %s %.0fms", name, outcome, (time.perf_counter() - started) * 1000)

    async def call(self, name, arguments=None):
        # Call a retry-safe tool, with backoff, rate-limit and login rules
        if name not in RETRY_SAFE:
            raise ValueError(f"{name} is not safe to retry; use call_once")
        if arguments is None:
            arguments = {}

        started = self.clock()
        attempt = 0
        renewed = False
        while True:
            try:
                return await self.invoke(name, arguments)
            except ZeptoAuthError:
                # Refresh the login once and reconnect
                if renewed:
                    raise
                renewed = True
                await self.close()
                await self.open(await self.renew_token())
                continue
            except ZeptoRateLimitError as exc:
                wait = exc.retry_after
                if wait is None:
                    wait = backoff(attempt)
                error = exc
            except ZeptoUnavailableError as exc:
                wait = backoff(attempt)
                error = exc

            attempt += 1
            if attempt >= MAX_ATTEMPTS or self.clock() - started + wait > RETRY_BUDGET_S:
                raise error
            await self.sleep(wait)

    async def call_once(self, name, arguments):
        # Call a tool exactly once: for placing an order, where a second call can order twice
        return await self.invoke(name, arguments)
