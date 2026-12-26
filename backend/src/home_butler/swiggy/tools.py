import json
import logging
import random
import time
from contextlib import AsyncExitStack, asynccontextmanager

import anyio
import httpx2
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client

# Calling Swiggy's MCP tools. Rules from Swiggy's docs:
# - data comes from structuredContent; a failure is isError or success: false
# - reads and cart updates may be retried with backoff (at most 30 s in all), a 429 waits
#   for Retry-After, and a 401 is answered by refreshing the login once
# - checkout is never retried: the server does not de-duplicate it

log = logging.getLogger("home_butler.swiggy")

# Safe to send again with the same arguments (reads, absolute cart state, idempotent confirm)
RETRY_SAFE = {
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
MAX_ATTEMPTS = 4
RETRY_BUDGET_S = 30.0
READ_TIMEOUT_S = 60.0  # check_payment_status holds the request for about 19 s

AUTH_STATUSES = {401, 419}  # 419: Swiggy session revoked
AUTH_RPC_CODES = {-32001}
# 403 / -32003: the login is valid but Swiggy refuses it (access taken away or not given).
# A new login does not help, so this is not a login error.
FORBIDDEN_STATUS = 403
FORBIDDEN_RPC_CODE = -32003
FORBIDDEN_MESSAGE = (
    "Swiggy is refusing Pantrio's requests for this account right now (403 Forbidden). "
    "Your Swiggy login is fine, so logging in again will not help"
)
RATE_LIMITED_RPC_CODE = -32000


# --------------------------------------------------
# 1. ERRORS
# --------------------------------------------------


class SwiggyError(Exception):
    def __init__(self, message, report_id=None):
        super().__init__(message)
        self.report_id = report_id  # give this to Swiggy support


class SwiggyToolError(SwiggyError):
    # Swiggy answered and said no (out of stock, below the minimum order, bad input)
    pass


class SwiggyAuthError(SwiggyError):
    # The Swiggy login has expired or was revoked
    pass


class SwiggyForbiddenError(SwiggyError):
    # Swiggy accepted the login but refuses the request: only Swiggy can change that
    pass


class SwiggyRateLimitError(SwiggyError):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class SwiggyUnavailableError(SwiggyError):
    # No usable answer: a timeout, a network failure or a server error
    pass


def classify(exc, status, retry_after):
    # Turn an MCP error (and the HTTP status we saw) into one of our errors
    if status == FORBIDDEN_STATUS or exc.code == FORBIDDEN_RPC_CODE:
        return SwiggyForbiddenError(FORBIDDEN_MESSAGE)
    if status in AUTH_STATUSES or exc.code in AUTH_RPC_CODES:
        return SwiggyAuthError("The Swiggy login has expired; log in again")
    if status == 429 or (status is None and exc.code == RATE_LIMITED_RPC_CODE):
        return SwiggyRateLimitError("Swiggy asked us to slow down", retry_after=retry_after)
    if status == 400:
        return SwiggyToolError(exc.message or "Swiggy did not accept the request")
    return SwiggyUnavailableError(f"Swiggy did not answer properly ({status or exc.code})")


# --------------------------------------------------
# 2. READ A TOOL RESULT
# --------------------------------------------------


def is_failure(payload):
    return isinstance(payload, dict) and payload.get("success") is False


def error_of(payload):
    # Swiggy's error message and report id, when the payload has them
    if not isinstance(payload, dict):
        return None, None

    error = payload.get("error")
    report = payload.get("reportId")
    if isinstance(error, dict):
        report = error.get("reportId", report)
        error = error.get("message")

    message = str(error) if error else None
    report = str(report) if report else None
    return message, report


def read_tool_result(result):
    # The tool's data and Swiggy's own message, or SwiggyToolError with Swiggy's reason
    text = None
    for block in result.content:
        if block.type == "text":
            text = block.text
            break

    envelope = None
    if text:
        try:
            envelope = json.loads(text)
        except json.JSONDecodeError:
            envelope = None  # a summary for people, not data
    structured = result.structured_content

    if result.is_error or is_failure(structured) or is_failure(envelope):
        message, report = error_of(structured)
        if message is None:
            message, report = error_of(envelope)
        raise SwiggyToolError(message or text or "Swiggy refused the request", report_id=report)

    if isinstance(structured, dict) and "success" in structured and "data" in structured:
        return {"data": structured["data"], "message": structured.get("message") or text}

    if structured:
        return {"data": structured, "message": text}

    if isinstance(envelope, dict):
        others = {}
        for key, value in envelope.items():
            if key not in ("success", "message", "data"):
                others[key] = value

        if "data" not in envelope:
            return {"data": others, "message": envelope.get("message")}

        data = envelope["data"]
        if isinstance(data, dict):
            data = {**others, **data}
        return {"data": data, "message": envelope.get("message")}

    raise SwiggyUnavailableError("Swiggy's answer had no data in it")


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
            raise SwiggyUnavailableError(f"Could not reach Swiggy: {type(exc).__name__}") from exc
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
    # One MCP session over Streamable HTTP for one user action (Swiggy: never one per call)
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
# 4. INSTAMART CONNECTION WITH RETRIES
# --------------------------------------------------


def backoff(attempt):
    base = 0.5 * 2.0**attempt  # 0.5, 1, 2, 4 s
    return base + random.random() * base * 0.3  # jitter


class Instamart:
    # A connection to Swiggy Instamart for one household and one user action.
    # opener(token) opens a tool session; get_token() and renew_token() give access tokens.
    def __init__(self, opener, get_token, renew_token, sleep=anyio.sleep, clock=time.monotonic):
        self.opener = opener
        self.get_token = get_token
        self.renew_token = renew_token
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
            log.warning("Swiggy connection did not close cleanly", exc_info=True)

    async def open(self, token):
        self.stack = AsyncExitStack()
        try:
            self.session = await self.stack.enter_async_context(self.opener(token))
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
            raise RuntimeError("Use Instamart inside 'async with'")
        started = time.perf_counter()
        outcome = "ok"
        try:
            return await self.session.call(name, arguments)
        except SwiggyError as exc:
            outcome = type(exc).__name__
            raise
        finally:
            # Tool name and timing only: arguments and answers are personal data
            log.info("swiggy %s %s %.0fms", name, outcome, (time.perf_counter() - started) * 1000)

    async def call(self, name, arguments=None):
        # Call a retry-safe tool, with Swiggy's backoff, rate-limit and login rules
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
            except SwiggyAuthError:
                # Refresh the login once and reconnect
                if renewed:
                    raise
                renewed = True
                await self.close()
                await self.open(await self.renew_token())
                continue
            except SwiggyRateLimitError as exc:
                wait = exc.retry_after
                if wait is None:
                    wait = backoff(attempt)
                error = exc
            except SwiggyUnavailableError as exc:
                wait = backoff(attempt)
                error = exc

            attempt += 1
            if attempt >= MAX_ATTEMPTS or self.clock() - started + wait > RETRY_BUDGET_S:
                raise error
            await self.sleep(wait)

    async def call_once(self, name, arguments):
        # Call a tool exactly once: for checkout, where a second call can order twice
        return await self.invoke(name, arguments)
