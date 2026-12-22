import logging
import time
import uuid
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx2
from fastapi import FastAPI, status
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.exc import IntegrityError

from home_butler import __version__
from home_butler.agent.model import AgentBusyError, AgentUnavailableError
from home_butler.api.deps import (
    get_agent_locks,
    get_agent_model,
    get_photo_reader,
    get_speaker,
    get_swiggy,
    get_transcriber,
)
from home_butler.api.routes import agent, health, households, items, plan, spending, swiggy
from home_butler.bot.telegram_app import build_bot, start_bot, stop_bot
from home_butler.core.config import admin_ids, get_settings
from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
from home_butler.core.logging import configure_logging, request_id
from home_butler.db.session import get_sessionmaker
from home_butler.inputs.video import extract_frames
from home_butler.swiggy.oauth import OAuthError
from home_butler.swiggy.tools import (
    SwiggyAuthError,
    SwiggyRateLimitError,
    SwiggyToolError,
    SwiggyUnavailableError,
)

DEFAULT_SWIGGY_CALLBACK = "/auth/swiggy/callback"

log = logging.getLogger("home_butler.http")


def error_response(code, exc, error=None):
    content = {"detail": str(exc)}
    if error:
        content["error"] = error
    return JSONResponse(status_code=code, content=content)


@asynccontextmanager
async def telegram_lifespan(app):
    # Runs the Telegram bot next to the web app, sharing its agent, Swiggy and locks
    settings = get_settings()
    if settings.telegram_bot_token is None or not settings.telegram_bot_token.get_secret_value():
        log.info("TELEGRAM_BOT_TOKEN is not set: the Telegram bot is off")
        yield
        return

    deps = {
        "get_model": get_agent_model,
        "get_transcriber": get_transcriber,
        "get_speaker": get_speaker,
        "get_photo_reader": get_photo_reader,
        "get_frames": extract_frames,
        "gateway": get_swiggy(),
        "locks": get_agent_locks(),
        "admins": admin_ids(settings),
        "sessions": get_sessionmaker(),
        "bot_username": None,
    }
    bot = build_bot(settings.telegram_bot_token.get_secret_value(), deps)
    await start_bot(bot)
    try:
        yield
    finally:
        await stop_bot(bot)


def create_app(with_bot=False):
    # with_bot: also run the Telegram bot (long polling) while the app runs, when
    # TELEGRAM_BOT_TOKEN is set. Tests leave it off.
    settings = get_settings()
    configure_logging(settings.log_level, json_logs=settings.app_env == "production")
    lifespan = telegram_lifespan if with_bot else None
    app = FastAPI(title="Home Butler", version=__version__, lifespan=lifespan)

    # --------------------------------------------------
    # 1. LOG EVERY REQUEST
    # --------------------------------------------------

    @app.middleware("http")
    async def log_requests(request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        token = request_id.set(rid)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = rid
            log.info(
                "%s %s %s %.0fms",
                request.method,
                request.url.path,
                response.status_code,
                (time.perf_counter() - started) * 1000,
            )
            return response
        except Exception:
            log.exception("%s %s failed", request.method, request.url.path)
            raise
        finally:
            request_id.reset(token)

    # --------------------------------------------------
    # 2. APP ERRORS AS HTTP STATUS CODES
    # --------------------------------------------------

    @app.exception_handler(NotFoundError)
    async def not_found(request, exc):
        return error_response(status.HTTP_404_NOT_FOUND, exc)

    @app.exception_handler(NotReadyError)
    async def not_ready(request, exc):
        return error_response(status.HTTP_409_CONFLICT, exc)

    @app.exception_handler(ConflictError)
    async def conflict(request, exc):
        return error_response(status.HTTP_409_CONFLICT, exc)

    @app.exception_handler(IntegrityError)
    async def integrity(request, exc):
        log.warning("Integrity error: %s", exc.orig)
        return error_response(status.HTTP_409_CONFLICT, "This clashes with saved data")

    # Bad units and impossible values from the services (UnitError is a ValueError too)
    @app.exception_handler(ValueError)
    async def bad_value(request, exc):
        return error_response(status.HTTP_422_UNPROCESSABLE_CONTENT, exc)

    # --------------------------------------------------
    # 3. SWIGGY ERRORS (Swiggy's messages are passed on as given)
    # --------------------------------------------------

    @app.exception_handler(SwiggyAuthError)
    async def swiggy_login(request, exc):
        # Tells clients to log in to Swiggy again
        return error_response(status.HTTP_409_CONFLICT, exc, "swiggy_login_needed")

    @app.exception_handler(SwiggyToolError)
    async def swiggy_refused(request, exc):
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": str(exc), "error": "swiggy_refused", "report_id": exc.report_id},
        )

    @app.exception_handler(SwiggyRateLimitError)
    async def swiggy_busy(request, exc):
        headers = None
        if exc.retry_after:
            headers = {"Retry-After": str(round(exc.retry_after))}
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": str(exc), "error": "swiggy_busy"},
            headers=headers,
        )

    @app.exception_handler(SwiggyUnavailableError)
    @app.exception_handler(OAuthError)
    @app.exception_handler(httpx2.HTTPError)
    async def swiggy_down(request, exc):
        log.warning("Swiggy unavailable: %s", exc)
        message = f"Swiggy could not be reached: {exc}"
        return error_response(status.HTTP_502_BAD_GATEWAY, message, "swiggy_down")

    # --------------------------------------------------
    # 4. AGENT MODEL ERRORS (not set up is a NotReadyError: 409)
    # --------------------------------------------------

    @app.exception_handler(AgentBusyError)
    async def agent_busy(request, exc):
        return error_response(status.HTTP_429_TOO_MANY_REQUESTS, exc, "agent_busy")

    @app.exception_handler(AgentUnavailableError)
    async def agent_down(request, exc):
        return error_response(status.HTTP_502_BAD_GATEWAY, exc, "agent_down")

    # --------------------------------------------------
    # 5. ROUTES
    # --------------------------------------------------

    app.include_router(health.router)
    for module in (households, items, plan, spending, swiggy, agent):
        app.include_router(module.router, prefix="/api")

    # Swiggy sends the browser back to the redirect URI registered with it,
    # so the login callback lives at that URI's path
    redirect = settings.swiggy_oauth_redirect_uri
    callback_path = urlsplit(redirect).path if redirect else DEFAULT_SWIGGY_CALLBACK
    app.add_api_route(
        callback_path or DEFAULT_SWIGGY_CALLBACK,
        swiggy.login_callback,
        methods=["GET"],
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    return app
