import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

import httpx2
from fastapi import FastAPI, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.exc import IntegrityError

from home_butler import __version__
from home_butler.api.routes import health, households, items, plan, spending, swiggy
from home_butler.core.config import get_settings
from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
from home_butler.core.logging import configure_logging, request_id
from home_butler.swiggy.oauth import OAuthError
from home_butler.swiggy.tools import (
    SwiggyAuthError,
    SwiggyRateLimitError,
    SwiggyToolError,
    SwiggyUnavailableError,
)

DEFAULT_SWIGGY_CALLBACK = "/auth/swiggy/callback"

log = logging.getLogger("home_butler.http")


def _error(code: int, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=code, content={"detail": str(exc)})


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, json_logs=settings.app_env == "production")
    app = FastAPI(title="Home Butler", version=__version__)

    @app.middleware("http")
    async def log_requests(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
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

    @app.exception_handler(NotFoundError)
    async def not_found(_: Request, exc: NotFoundError) -> JSONResponse:
        return _error(status.HTTP_404_NOT_FOUND, exc)

    @app.exception_handler(NotReadyError)
    async def not_ready(_: Request, exc: NotReadyError) -> JSONResponse:
        return _error(status.HTTP_409_CONFLICT, exc)

    @app.exception_handler(ConflictError)
    async def conflict(_: Request, exc: ConflictError) -> JSONResponse:
        return _error(status.HTTP_409_CONFLICT, exc)

    @app.exception_handler(IntegrityError)
    async def integrity(_: Request, exc: IntegrityError) -> JSONResponse:
        log.warning("Integrity error: %s", exc.orig)
        return _error(status.HTTP_409_CONFLICT, ConflictError("This clashes with saved data"))

    # Bad units and impossible values from the services (UnitError is a ValueError too).
    @app.exception_handler(ValueError)
    async def bad_value(_: Request, exc: ValueError) -> JSONResponse:
        return _error(status.HTTP_422_UNPROCESSABLE_CONTENT, exc)

    # Swiggy. Its messages are passed on as given; the login one tells clients to log in again.
    @app.exception_handler(SwiggyAuthError)
    async def swiggy_login(_: Request, exc: SwiggyAuthError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": str(exc), "error": "swiggy_login_needed"},
        )

    @app.exception_handler(SwiggyToolError)
    async def swiggy_refused(_: Request, exc: SwiggyToolError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": str(exc), "error": "swiggy_refused", "report_id": exc.report_id},
        )

    @app.exception_handler(SwiggyRateLimitError)
    async def swiggy_busy(_: Request, exc: SwiggyRateLimitError) -> JSONResponse:
        headers = {"Retry-After": str(round(exc.retry_after))} if exc.retry_after else None
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": str(exc), "error": "swiggy_busy"},
            headers=headers,
        )

    @app.exception_handler(SwiggyUnavailableError)
    @app.exception_handler(OAuthError)
    @app.exception_handler(httpx2.HTTPError)
    async def swiggy_down(_: Request, exc: Exception) -> JSONResponse:
        log.warning("Swiggy unavailable: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"detail": f"Swiggy could not be reached: {exc}", "error": "swiggy_down"},
        )

    app.include_router(health.router)
    for module in (households, items, plan, spending, swiggy):
        app.include_router(module.router, prefix="/api")
    # Swiggy sends the browser back to the redirect URI registered with it, so the login
    # callback lives at that URI's path.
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
