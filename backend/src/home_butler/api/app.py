import ipaddress
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
from fastapi import FastAPI, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError

from home_butler import __version__
from home_butler.agent.model import AgentBusyError, AgentUnavailableError
from home_butler.api.deps import (
    DishPhotosDep,
    get_agent_locks,
    get_agent_model,
    get_photo_reader,
    get_speaker,
    get_swiggy,
    get_transcriber,
    get_zepto,
)
from home_butler.api.routes import (
    agent,
    health,
    households,
    items,
    plan,
    spending,
    swiggy,
    web,
    zepto,
)
from home_butler.bot.telegram_app import build_bot, start_bot, stop_bot
from home_butler.core.config import admin_ids, get_settings
from home_butler.core.errors import (
    ConflictError,
    NotFoundError,
    NotReadyError,
    TooManyRequestsError,
)
from home_butler.core.logging import configure_logging, request_id
from home_butler.db.session import get_sessionmaker
from home_butler.inputs.video import extract_frames
from home_butler.meals import photos
from home_butler.swiggy.oauth import OAuthError
from home_butler.swiggy.tools import (
    SwiggyAuthError,
    SwiggyForbiddenError,
    SwiggyRateLimitError,
    SwiggyToolError,
    SwiggyUnavailableError,
)
from home_butler.web.auth import AuthError
from home_butler.zepto.oauth import OAuthError as ZeptoOAuthError
from home_butler.zepto.tools import (
    ZeptoAuthError,
    ZeptoForbiddenError,
    ZeptoRateLimitError,
    ZeptoToolError,
    ZeptoUnavailableError,
)

DEFAULT_SWIGGY_CALLBACK = "/auth/swiggy/callback"
DEFAULT_ZEPTO_CALLBACK = "/auth/zepto/callback"

# The admin API and its docs answer only on this machine, never through the tunnel
LOCAL_ONLY = ("/api", "/docs", "/redoc", "/openapi.json")
# Headers a proxy or tunnel adds (cloudflared sets Cf-Connecting-Ip and X-Forwarded-For)
PROXY_HEADERS = ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "forwarded", "x-real-ip")

# A request id from the caller is kept only when it is short and plain (it goes in the logs)
SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

# What the web app may load: its own files, Telegram's Mini App script, Swiggy's and
# Zepto's product photos, Unsplash's dish photos and the spoken reply (a data: URL).
# Only Telegram may show it inside a frame.
APP_POLICY = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self' https://telegram.org",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: https://*.swiggy.com https://cdn.zeptonow.com "
        "https://images.unsplash.com",
        "media-src 'self' data: blob:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org",
    )
)
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=(), payment=()",
}
# Answers about the household are never kept by a browser or proxy cache
PRIVATE_PATHS = ("/web", "/auth")
PICTURE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}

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
        "zepto": get_zepto(),
        "locks": get_agent_locks(),
        "admins": admin_ids(settings),
        "sessions": get_sessionmaker(),
        "bot_username": None,
    }
    bot = build_bot(settings.telegram_bot_token.get_secret_value(), deps)
    await start_bot(bot, settings.public_url)
    app.state.bot_username = bot.bot.username  # for the web app's "log in with Telegram"
    app.state.bot = bot  # the Swiggy login callback tells the chat it started from
    try:
        yield
    finally:
        await stop_bot(bot)


def is_local(request):
    # Straight from this machine (or its Docker network), not through a proxy or tunnel.
    # Uvicorn always gives an IP address; only the test client has a name instead.
    for header in PROXY_HEADERS:
        if header in request.headers:
            return False
    host = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host == "testclient"
    return address.is_loopback or address.is_private


def create_app(with_bot=False):
    # with_bot: also run the Telegram bot (long polling) while the app runs, when
    # TELEGRAM_BOT_TOKEN is set. Tests leave it off.
    settings = get_settings()
    configure_logging(settings.log_level, json_logs=settings.app_env == "production")
    lifespan = telegram_lifespan if with_bot else None
    app = FastAPI(title="Home Butler", version=__version__, lifespan=lifespan)
    app.state.bot_username = None
    app.state.bot = None
    app.state.login_starts = {}  # caller -> when they last started a web login

    # --------------------------------------------------
    # 1. LOG EVERY REQUEST
    # --------------------------------------------------

    @app.middleware("http")
    async def log_requests(request, call_next):
        given = request.headers.get("X-Request-ID", "")
        rid = given if SAFE_REQUEST_ID.fullmatch(given) else uuid.uuid4().hex[:12]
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

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        path = request.url.path
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        # The admin docs (this PC only) load their page from a CDN, so no policy there
        if not path.startswith(LOCAL_ONLY):
            response.headers.setdefault("Content-Security-Policy", APP_POLICY)
        if path.startswith(PRIVATE_PATHS):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.middleware("http")
    async def admin_api_only_here(request, call_next):
        # The admin API has no sign-in: it is for this PC only. Through the tunnel only the
        # web app (/web, /app) and /health answer.
        if request.url.path.startswith(LOCAL_ONLY) and not is_local(request):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        return await call_next(request)

    # --------------------------------------------------
    # 2. APP ERRORS AS HTTP STATUS CODES
    # --------------------------------------------------

    @app.exception_handler(AuthError)
    async def not_signed_in(request, exc):
        return error_response(status.HTTP_401_UNAUTHORIZED, exc, "sign_in")

    @app.exception_handler(NotFoundError)
    async def not_found(request, exc):
        return error_response(status.HTTP_404_NOT_FOUND, exc)

    @app.exception_handler(NotReadyError)
    async def not_ready(request, exc):
        return error_response(status.HTTP_409_CONFLICT, exc)

    @app.exception_handler(ConflictError)
    async def conflict(request, exc):
        return error_response(status.HTTP_409_CONFLICT, exc)

    @app.exception_handler(TooManyRequestsError)
    async def too_many(request, exc):
        return error_response(status.HTTP_429_TOO_MANY_REQUESTS, exc, "too_many")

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

    @app.exception_handler(SwiggyForbiddenError)
    async def swiggy_forbidden(request, exc):
        # The login is fine but Swiggy refuses it: clients must not ask for a new login
        return error_response(status.HTTP_409_CONFLICT, exc, "swiggy_forbidden")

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
    async def swiggy_down(request, exc):
        log.warning("Swiggy unavailable: %s", exc)
        message = f"Swiggy could not be reached: {exc}"
        return error_response(status.HTTP_502_BAD_GATEWAY, message, "swiggy_down")

    # Zepto's errors, the same way
    @app.exception_handler(ZeptoAuthError)
    async def zepto_login(request, exc):
        return error_response(status.HTTP_409_CONFLICT, exc, "zepto_login_needed")

    @app.exception_handler(ZeptoForbiddenError)
    async def zepto_forbidden(request, exc):
        # The login is fine but Zepto refuses it: clients must not ask for a new login
        return error_response(status.HTTP_409_CONFLICT, exc, "zepto_forbidden")

    @app.exception_handler(ZeptoToolError)
    async def zepto_refused(request, exc):
        return error_response(status.HTTP_409_CONFLICT, exc, "zepto_refused")

    @app.exception_handler(ZeptoRateLimitError)
    async def zepto_busy(request, exc):
        headers = None
        if exc.retry_after:
            headers = {"Retry-After": str(round(exc.retry_after))}
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": str(exc), "error": "zepto_busy"},
            headers=headers,
        )

    @app.exception_handler(ZeptoUnavailableError)
    @app.exception_handler(ZeptoOAuthError)
    async def zepto_down(request, exc):
        log.warning("Zepto unavailable: %s", exc)
        message = f"Zepto could not be reached: {exc}"
        return error_response(status.HTTP_502_BAD_GATEWAY, message, "zepto_down")

    @app.exception_handler(httpx2.HTTPError)
    async def store_down(request, exc):
        # A network error from either store's login server
        log.warning("Store unavailable: %s", type(exc).__name__)
        message = f"The store could not be reached: {type(exc).__name__}"
        return error_response(status.HTTP_502_BAD_GATEWAY, message, "store_down")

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
    for module in (households, items, plan, spending, swiggy, zepto, agent):
        app.include_router(module.router, prefix="/api")
    app.include_router(web.router)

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

    # The same for Zepto's login
    redirect = settings.zepto_oauth_redirect_uri
    callback_path = urlsplit(redirect).path if redirect else DEFAULT_ZEPTO_CALLBACK
    app.add_api_route(
        callback_path or DEFAULT_ZEPTO_CALLBACK,
        zepto.login_callback,
        methods=["GET"],
        response_class=HTMLResponse,
        include_in_schema=False,
    )

    # AI pictures of dishes, for the app's <img> tags (which send no sign-in). They show a
    # dish, nothing about a household, and their names are random.
    @app.get("/dish-photos/{file_name}", include_in_schema=False)
    def dish_photo(file_name: str, sources: DishPhotosDep):
        path = photos.picture_path(sources["folder"], file_name)
        if path is None:
            raise NotFoundError("No such picture")
        return FileResponse(
            path,
            media_type=PICTURE_TYPES[path.suffix],
            headers={"Cache-Control": "public, max-age=604800, immutable"},
        )

    # The built web app (npm run build in frontend/), when it is there
    dist = Path(settings.frontend_dist)
    if (dist / "index.html").is_file():
        app.mount("/app", StaticFiles(directory=dist, html=True), name="app")

        @app.get("/", include_in_schema=False)
        def home():
            return RedirectResponse("/app/")

    return app
