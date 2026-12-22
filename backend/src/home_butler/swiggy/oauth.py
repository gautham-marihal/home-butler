import base64
import hashlib
import json
import secrets
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

# OAuth 2.1 with PKCE against Swiggy's login server. HTTP only, nothing is stored here.
# The endpoints are discovered: the MCP server's resource metadata (RFC 9728) names the
# login server, and that server's metadata (RFC 8414) lists the endpoints.

SCOPE = "mcp:tools"
CLIENT_NAME = "Home Butler"


class OAuthError(Exception):
    # Swiggy's login server refused a request
    def __init__(self, message, error=None):
        super().__init__(message)
        self.error = error  # the OAuth error code, e.g. "invalid_grant"


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


def origin(url):
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def read_json(response, what):
    # The JSON body of a good answer, or OAuthError with Swiggy's reason
    try:
        body = response.json()
    except json.JSONDecodeError:
        body = None

    if response.is_success and isinstance(body, dict):
        return body

    error = None
    detail = None
    if isinstance(body, dict):
        error = body.get("error")
        detail = body.get("error_description")
    if not isinstance(error, str):
        error = None

    raise OAuthError(
        f"{what} failed ({response.status_code}): {detail or error or 'no details'}",
        error=error,
    )


# --------------------------------------------------
# 2. FIND SWIGGY'S LOGIN SERVER
# --------------------------------------------------


async def discover(http, mcp_url):
    resource = read_json(
        await http.get(f"{origin(mcp_url)}/.well-known/oauth-protected-resource"),
        "Reading Swiggy's resource metadata",
    )
    servers = resource.get("authorization_servers") or []
    if not servers:
        raise OAuthError("Swiggy's resource metadata names no authorization server")

    issuer = str(servers[0]).rstrip("/")
    path = urlsplit(issuer).path  # RFC 8414: the issuer's path goes after the well-known part
    meta = read_json(
        await http.get(f"{origin(issuer)}/.well-known/oauth-authorization-server{path}"),
        "Reading Swiggy's login server metadata",
    )

    server = {}
    for key in ("issuer", "authorization_endpoint", "token_endpoint", "registration_endpoint"):
        if key not in meta:
            raise OAuthError(f"Swiggy's login server metadata has no {key}")
        server[key] = meta[key]
    return server


async def register_client(http, server, redirect_uri):
    # Dynamic Client Registration (RFC 7591): Swiggy gives us a public client id
    response = await http.post(
        server["registration_endpoint"],
        json={
            "client_name": CLIENT_NAME,
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": SCOPE,
        },
    )
    body = read_json(response, "Registering with Swiggy")

    client_id = body.get("client_id")
    if not isinstance(client_id, str) or not client_id:
        raise OAuthError("Swiggy's registration answer has no client_id")
    return client_id


# --------------------------------------------------
# 3. LOGIN LINK WITH PKCE
# --------------------------------------------------


def new_state():
    return secrets.token_urlsafe(32)


def pkce_pair():
    # A code verifier and its S256 challenge (RFC 7636)
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


def authorization_url(server, client_id, redirect_uri, challenge, state):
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
    return f"{server['authorization_endpoint']}?{query}"


# --------------------------------------------------
# 4. TOKENS
# --------------------------------------------------


def make_tokens(body, now):
    access = body.get("access_token")
    expires_in = body.get("expires_in")
    if not isinstance(access, str) or not isinstance(expires_in, int | float):
        raise OAuthError("Swiggy's token answer is missing access_token or expires_in")

    refresh_token = body.get("refresh_token")
    if not isinstance(refresh_token, str):
        refresh_token = None

    return {
        "access_token": access,
        "refresh_token": refresh_token,
        "expires_at": now + timedelta(seconds=expires_in),
    }


async def exchange_code(http, server, code, verifier, client_id, redirect_uri, now):
    response = await http.post(
        server["token_endpoint"],
        json={
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
        },
    )
    return make_tokens(read_json(response, "Finishing the Swiggy login"), now)


async def refresh(http, server, refresh_token, now):
    # The refresh token rotates: keep the new one this returns
    response = await http.post(
        server["token_endpoint"],
        json={"grant_type": "refresh_token", "refresh_token": refresh_token},
    )
    return make_tokens(read_json(response, "Refreshing the Swiggy login"), now)


async def logout(http, server, access_token):
    # Ends the session on Swiggy's side (POST /auth/logout, under the issuer)
    response = await http.post(
        f"{server['issuer']}/logout", headers={"Authorization": f"Bearer {access_token}"}
    )
    if not response.is_success:
        read_json(response, "Logging out of Swiggy")  # raises with Swiggy's reason


def token_subject(access_token):
    # Swiggy's user id from the token's "user_id" claim, read without verifying.
    # Only used to notice a different Swiggy account; it is hashed before it is stored.
    try:
        payload = access_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return None

    if not isinstance(claims, dict) or claims.get("user_id") is None:
        return None
    return str(claims["user_id"])
