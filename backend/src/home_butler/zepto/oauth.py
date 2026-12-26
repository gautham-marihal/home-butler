import base64
import hashlib
import json
import secrets
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

# OAuth 2.1 with PKCE against Zepto's login server. HTTP only, nothing is stored here.
# Everything is discovered, not written in: the MCP server's resource metadata (RFC 9728)
# names the login server and the scopes, and that server's metadata (RFC 8414) lists the
# endpoints. Zepto's token and revoke endpoints take form-encoded bodies (RFC 6749, 7009).

CLIENT_NAME = "Pantrio"


class OAuthError(Exception):
    # Zepto's login server refused a request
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
    # The JSON body of a good answer, or OAuthError with Zepto's reason
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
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
# 2. FIND ZEPTO'S LOGIN SERVER
# --------------------------------------------------


async def discover(http, mcp_url):
    resource = read_json(
        await http.get(f"{origin(mcp_url)}/.well-known/oauth-protected-resource"),
        "Reading Zepto's resource metadata",
    )
    servers = resource.get("authorization_servers") or []
    if not servers:
        raise OAuthError("Zepto's resource metadata names no authorization server")

    issuer = str(servers[0]).rstrip("/")
    path = urlsplit(issuer).path  # RFC 8414: the issuer's path goes after the well-known part
    meta = read_json(
        await http.get(f"{origin(issuer)}/.well-known/oauth-authorization-server{path}"),
        "Reading Zepto's login server metadata",
    )

    server = {}
    for key in ("issuer", "authorization_endpoint", "token_endpoint", "registration_endpoint"):
        if key not in meta:
            raise OAuthError(f"Zepto's login server metadata has no {key}")
        server[key] = meta[key]
    server["revocation_endpoint"] = meta.get("revocation_endpoint")

    # The scopes Zepto lists for its tools; the login asks for these, so nothing is missing
    scopes = resource.get("scopes_supported") or meta.get("scopes_supported") or []
    server["scope"] = " ".join(str(s) for s in scopes)
    server["resource"] = resource.get("resource") or origin(mcp_url)
    return server


async def register_client(http, server, redirect_uri):
    # Dynamic Client Registration (RFC 7591): Zepto gives us a public client id
    body = {
        "client_name": CLIENT_NAME,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    if server["scope"]:
        body["scope"] = server["scope"]
    answer = read_json(
        await http.post(server["registration_endpoint"], json=body), "Registering with Zepto"
    )

    client_id = answer.get("client_id")
    if not isinstance(client_id, str) or not client_id:
        raise OAuthError("Zepto's registration answer has no client_id")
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
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "resource": server["resource"],  # RFC 8707: the token is for Zepto's MCP server
    }
    if server["scope"]:
        query["scope"] = server["scope"]
    return f"{server['authorization_endpoint']}?{urlencode(query)}"


# --------------------------------------------------
# 4. TOKENS
# --------------------------------------------------


def make_tokens(body, now):
    access = body.get("access_token")
    expires_in = body.get("expires_in")
    if not isinstance(access, str) or not isinstance(expires_in, int | float):
        raise OAuthError("Zepto's token answer is missing access_token or expires_in")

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
        data={
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "resource": server["resource"],
        },
    )
    return make_tokens(read_json(response, "Finishing the Zepto login"), now)


async def refresh(http, server, refresh_token, client_id, now):
    # The refresh token may rotate: keep the new one this returns
    response = await http.post(
        server["token_endpoint"],
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
            "resource": server["resource"],
        },
    )
    return make_tokens(read_json(response, "Refreshing the Zepto login"), now)


async def revoke(http, server, token, client_id):
    # Ends the login on Zepto's side (RFC 7009), when Zepto offers it
    if not server.get("revocation_endpoint"):
        return
    response = await http.post(
        server["revocation_endpoint"], data={"token": token, "client_id": client_id}
    )
    if not response.is_success:
        read_json(response, "Logging out of Zepto")  # raises with Zepto's reason
