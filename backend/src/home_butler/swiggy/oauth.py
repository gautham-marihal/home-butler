"""OAuth 2.1 with PKCE against Swiggy's login server: HTTP only, nothing stored here.

Endpoints are discovered, not written down: the MCP server's resource metadata (RFC 9728)
names the authorization server, whose metadata (RFC 8414) lists the endpoints.
"""

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx2

SCOPE = "mcp:tools"
CLIENT_NAME = "Home Butler"


class OAuthError(Exception):
    """Swiggy's login server refused a request."""

    def __init__(self, message: str, *, error: str | None = None) -> None:
        super().__init__(message)
        self.error = error  # the OAuth error code, e.g. "invalid_grant"


@dataclass(frozen=True)
class AuthServer:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_at: datetime


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _json(response: httpx2.Response, what: str) -> dict[str, Any]:
    try:
        body = response.json()
    except json.JSONDecodeError:
        body = None
    if response.is_success and isinstance(body, dict):
        return body
    error = body.get("error") if isinstance(body, dict) else None
    detail = body.get("error_description") if isinstance(body, dict) else None
    raise OAuthError(
        f"{what} failed ({response.status_code}): {detail or error or 'no details'}",
        error=error if isinstance(error, str) else None,
    )


async def discover(http: httpx2.AsyncClient, mcp_url: str) -> AuthServer:
    resource = _json(
        await http.get(f"{_origin(mcp_url)}/.well-known/oauth-protected-resource"),
        "Reading Swiggy's resource metadata",
    )
    servers = resource.get("authorization_servers") or []
    if not servers:
        raise OAuthError("Swiggy's resource metadata names no authorization server")
    issuer = str(servers[0]).rstrip("/")
    path = urlsplit(issuer).path  # RFC 8414: the issuer's path goes after the well-known part
    meta = _json(
        await http.get(f"{_origin(issuer)}/.well-known/oauth-authorization-server{path}"),
        "Reading Swiggy's login server metadata",
    )
    try:
        return AuthServer(
            issuer=meta["issuer"],
            authorization_endpoint=meta["authorization_endpoint"],
            token_endpoint=meta["token_endpoint"],
            registration_endpoint=meta["registration_endpoint"],
        )
    except KeyError as exc:
        raise OAuthError(f"Swiggy's login server metadata has no {exc.args[0]}") from exc


async def register_client(http: httpx2.AsyncClient, server: AuthServer, redirect_uri: str) -> str:
    """Dynamic Client Registration (RFC 7591): Swiggy issues a public client id."""
    body = _json(
        await http.post(
            server.registration_endpoint,
            json={
                "client_name": CLIENT_NAME,
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
                "scope": SCOPE,
            },
        ),
        "Registering with Swiggy",
    )
    client_id = body.get("client_id")
    if not isinstance(client_id, str) or not client_id:
        raise OAuthError("Swiggy's registration answer has no client_id")
    return client_id


def new_state() -> str:
    return secrets.token_urlsafe(32)


def pkce_pair() -> tuple[str, str]:
    """A code verifier and its S256 challenge (RFC 7636)."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


def authorization_url(
    server: AuthServer, *, client_id: str, redirect_uri: str, challenge: str, state: str
) -> str:
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "scope": SCOPE,
        }
    )
    return f"{server.authorization_endpoint}?{query}"


def _token_set(body: dict[str, Any], now: datetime) -> TokenSet:
    access = body.get("access_token")
    expires_in = body.get("expires_in")
    if not isinstance(access, str) or not isinstance(expires_in, int | float):
        raise OAuthError("Swiggy's token answer is missing access_token or expires_in")
    refresh = body.get("refresh_token")
    return TokenSet(
        access_token=access,
        refresh_token=refresh if isinstance(refresh, str) else None,
        expires_at=now + timedelta(seconds=expires_in),
    )


async def exchange_code(
    http: httpx2.AsyncClient,
    server: AuthServer,
    *,
    code: str,
    verifier: str,
    client_id: str,
    redirect_uri: str,
    now: datetime,
) -> TokenSet:
    body = _json(
        await http.post(
            server.token_endpoint,
            json={
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
            },
        ),
        "Finishing the Swiggy login",
    )
    return _token_set(body, now)


async def refresh(
    http: httpx2.AsyncClient, server: AuthServer, *, refresh_token: str, now: datetime
) -> TokenSet:
    """A new access token; the refresh token rotates, so keep the one this returns."""
    body = _json(
        await http.post(
            server.token_endpoint,
            json={"grant_type": "refresh_token", "refresh_token": refresh_token},
        ),
        "Refreshing the Swiggy login",
    )
    return _token_set(body, now)


async def logout(http: httpx2.AsyncClient, server: AuthServer, *, access_token: str) -> None:
    """Ends the session on Swiggy's side (POST /auth/logout, under the issuer)."""
    response = await http.post(
        f"{server.issuer}/logout", headers={"Authorization": f"Bearer {access_token}"}
    )
    if not response.is_success:
        _json(response, "Logging out of Swiggy")  # raises with Swiggy's reason


def token_subject(access_token: str) -> str | None:
    """Swiggy's user id from the token's `user_id` claim, read without verifying.

    Used only to notice a different Swiggy account; it is hashed before it is stored.
    """
    try:
        payload = access_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return None
    user = claims.get("user_id") if isinstance(claims, dict) else None
    return str(user) if user is not None else None
