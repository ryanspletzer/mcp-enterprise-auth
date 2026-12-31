#!/usr/bin/env python3
"""
MCP Confidential Client - Auth Code + PKCE + Client Secret

This client demonstrates:
1. OAuth Authorization Code flow with PKCE
2. Client authentication with client_secret
3. Token acquisition from Entra ID
4. Authenticated MCP API calls

This client is a CONFIDENTIAL client with both client_id and client_secret.
The client_secret provides additional security during token exchange.
"""

import asyncio
import hashlib
import re
import secrets
import time
import webbrowser
from base64 import urlsafe_b64encode
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import structlog

logger = structlog.get_logger()

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _require_https(url: str, allow_http: bool) -> None:
    """Refuse a server URL that would let someone on the network read the access token."""
    parsed = httpx.URL(url)
    if parsed.scheme == "https":
        return
    if parsed.scheme == "http" and (allow_http or parsed.host in LOOPBACK_HOSTS):
        return
    raise ValueError(
        f"MCP_SERVER_URL must use https unless it is on this machine: {url!r} "
        "(MCP_SERVER_ALLOW_HTTP=true accepts http on a network you trust)"
    )


def _describe_error(response: httpx.Response) -> str:
    """Describe an error response without trusting its body.

    The body is shortened, and repr() escapes characters that could control the terminal
    or forge a log line.
    """
    return f"HTTP {response.status_code}: {response.text[:500]!r}"


def _escape_log_values(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """Escape logged strings that contain control characters, such as values from a server."""
    return {
        key: repr(value) if isinstance(value, str) and not value.isprintable() else value
        for key, value in event_dict.items()
    }


class OAuthCallbackHandler(BaseHTTPRequestHandler):
    """HTTP handler for OAuth callback.

    Any web page can send the browser here, so a request counts only if it has the state
    of the sign-in in progress. Nothing from the request is copied into the page.
    """

    # A connection that sends nothing must not block the callback
    timeout = 5

    expected_path: str = "/callback"
    expected_state: str | None = None
    authorization_code: str | None = None
    error: str | None = None
    error_description: str | None = None

    @classmethod
    def expect(cls, path: str | None, state: str | None) -> None:
        """Wait for a new callback, and forget the previous one."""
        cls.expected_path = path or "/"
        cls.expected_state = state
        cls.authorization_code = None
        cls.error = None
        cls.error_description = None

    def do_GET(self) -> None:
        """Handle OAuth callback."""
        cls = OAuthCallbackHandler
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        state = params.get("state", [""])[0]

        if (
            parsed.path != cls.expected_path
            or cls.expected_state is None
            or not secrets.compare_digest(state.encode(), cls.expected_state.encode())
        ):
            logger.warning("callback_ignored", reason="wrong path or state")
            self._send_page(400, "Invalid callback")
        elif "code" in params:
            cls.authorization_code = params["code"][0]
            self._send_page(200, "Authentication successful!")
        elif "error" in params:
            error = params["error"][0]
            cls.error = error if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", error) else "unknown_error"
            cls.error_description = params.get("error_description", [""])[0][:500]
            self._send_page(400, "Authentication failed!")
        else:
            self._send_page(400, "Invalid callback")

    def _send_page(self, status: int, title: str) -> None:
        """Send a fixed page. The title must not come from the request."""
        body = (
            f"<html><body><h1>{title}</h1>"
            "<p>You can close this window and return to the terminal.</p>"
            "</body></html>"
        ).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        """Suppress default logging."""
        pass


class MCPConfidentialClient:
    """MCP Confidential Client with client_id and client_secret."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        tenant_id: str,
        mcp_server_url: str,
        redirect_uri: str = "http://localhost:8080/callback",
        scope: str = "api://mcp-server/.default",
        allow_http: bool = False,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.tenant_id = tenant_id
        self.mcp_server_url = mcp_server_url.rstrip("/")
        _require_https(self.mcp_server_url, allow_http)
        self.redirect_uri = redirect_uri
        self.scope = scope
        self.access_token: str | None = None
        self.refresh_token: str | None = None

        # Construct Entra ID endpoints
        authority = f"https://login.microsoftonline.com/{tenant_id}"
        self.authorization_endpoint = f"{authority}/oauth2/v2.0/authorize"
        self.token_endpoint = f"{authority}/oauth2/v2.0/token"

    def _generate_pkce_pair(self) -> tuple[str, str]:
        """Generate PKCE code_verifier and code_challenge."""
        # Generate code_verifier (43-128 chars, URL-safe base64)
        code_verifier = urlsafe_b64encode(secrets.token_bytes(32)).decode("utf-8")
        code_verifier = code_verifier.rstrip("=")

        # Generate code_challenge (SHA256 hash of verifier)
        challenge_bytes = hashlib.sha256(code_verifier.encode("utf-8")).digest()
        code_challenge = urlsafe_b64encode(challenge_bytes).decode("utf-8")
        code_challenge = code_challenge.rstrip("=")

        return code_verifier, code_challenge

    def _start_callback_server(self, expected_state: str, timeout: int = 300) -> str:
        """Start local HTTP server to receive OAuth callback."""
        redirect = urlparse(self.redirect_uri)
        port = int(redirect.port or 8080)
        handler = OAuthCallbackHandler
        handler.expect(redirect.path, expected_state)
        deadline = time.monotonic() + timeout

        with HTTPServer(("localhost", port), handler) as server:
            logger.info("callback_server_started", port=port, timeout=timeout)

            # Requests without the expected state are ignored, so keep waiting after one
            while handler.authorization_code is None and handler.error is None:
                server.timeout = deadline - time.monotonic()
                if server.timeout <= 0:
                    raise TimeoutError("No valid OAuth callback was received in time")
                server.handle_request()

        code, error, description = (
            handler.authorization_code,
            handler.error,
            handler.error_description,
        )
        handler.expect(redirect.path, None)

        if code is None:
            # repr() because the description can contain any character
            logger.error("oauth_callback_error", error=error, description=repr(description))
            raise Exception(f"OAuth error: {error}: {description!r}")

        return code

    async def authorize(self) -> str:
        """Perform OAuth Authorization Code flow with PKCE and client authentication."""
        logger.info(
            "authorization_flow_starting",
            client_id=self.client_id,
            tenant_id=self.tenant_id,
            client_type="confidential",
        )

        # Generate PKCE pair (still recommended even with client_secret)
        code_verifier, code_challenge = self._generate_pkce_pair()
        state = secrets.token_urlsafe(32)

        logger.info("pkce_generated", code_challenge_method="S256")

        # Build authorization URL
        auth_params = {
            "client_id": self.client_id,
            "response_type": "code",
            "redirect_uri": self.redirect_uri,
            "scope": self.scope,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "response_mode": "query",
        }

        auth_url = f"{self.authorization_endpoint}?{urlencode(auth_params)}"
        logger.info("opening_browser_for_authorization")

        # Open browser for user authorization
        webbrowser.open(auth_url)

        # Wait for callback
        logger.info("waiting_for_oauth_callback")
        authorization_code = self._start_callback_server(expected_state=state)

        logger.info("authorization_code_received")

        # Exchange code for token (with client authentication)
        return await self._exchange_code_for_token(authorization_code, code_verifier)

    async def _exchange_code_for_token(self, authorization_code: str, code_verifier: str) -> str:
        """Exchange authorization code for access token with client authentication."""
        logger.info("exchanging_code_for_token", auth_method="client_secret_post")

        # Confidential client includes client_secret in token request
        token_params = {
            "client_id": self.client_id,
            "client_secret": self.client_secret,  # Client authentication
            "grant_type": "authorization_code",
            "code": authorization_code,
            "redirect_uri": self.redirect_uri,
            "code_verifier": code_verifier,
        }

        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.token_endpoint,
                data=token_params,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )

            if response.status_code != 200:
                error = _describe_error(response)
                logger.error("token_exchange_failed", error=error)
                raise Exception(f"Token exchange failed: {error}")

            token_response = response.json()
            self.access_token = token_response["access_token"]
            self.refresh_token = token_response.get("refresh_token")

            logger.info(
                "token_acquired",
                expires_in=token_response.get("expires_in"),
                token_type=token_response.get("token_type"),
                has_refresh_token=self.refresh_token is not None,
            )

            return self.access_token

    async def refresh_access_token(self) -> str:
        """Refresh access token using refresh token with client authentication."""
        if not self.refresh_token:
            raise Exception("No refresh token available")

        logger.info("refreshing_access_token", auth_method="client_secret_post")

        token_params = {
            "client_id": self.client_id,
            "client_secret": self.client_secret,  # Client authentication required
            "grant_type": "refresh_token",
            "refresh_token": self.refresh_token,
            "scope": self.scope,
        }

        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.token_endpoint,
                data=token_params,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )

            if response.status_code != 200:
                error = _describe_error(response)
                logger.error("token_refresh_failed", error=error)
                raise Exception(f"Token refresh failed: {error}")

            token_response = response.json()
            self.access_token = token_response["access_token"]
            self.refresh_token = token_response.get("refresh_token", self.refresh_token)

            logger.info(
                "token_refreshed",
                expires_in=token_response.get("expires_in"),
            )

            return self.access_token

    async def call_mcp_api(
        self, endpoint: str, method: str = "GET", *, send_token: bool = True, **kwargs: Any
    ) -> dict:
        """Make a call to the MCP API, with the access token unless send_token is False."""
        if send_token and not self.access_token:
            raise Exception("Must call authorize() first to get access token")

        url = f"{self.mcp_server_url}{endpoint}"
        headers = kwargs.pop("headers", {})
        if send_token:
            headers = {"Authorization": f"Bearer {self.access_token}", **headers}

        logger.info("calling_mcp_api", method=method, endpoint=endpoint)

        # Over http, a proxy from the environment would see the token
        trust_env = httpx.URL(url).scheme == "https"
        async with httpx.AsyncClient(trust_env=trust_env) as client:
            response = await client.request(method, url, headers=headers, **kwargs)

            if response.status_code >= 400:
                error = _describe_error(response)
                logger.error("mcp_api_call_failed", error=error)
                raise Exception(f"MCP API call failed: {error}")

            logger.info("mcp_api_call_successful", status_code=response.status_code)
            return response.json()


async def main() -> None:
    """Main client flow."""
    import os

    # Configure structured logging
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            _escape_log_values,
            structlog.dev.ConsoleRenderer(),
        ]
    )

    # Configuration from environment
    client_id = os.getenv("CLIENT_ID")
    client_secret = os.getenv("CLIENT_SECRET")
    tenant_id = os.getenv("TENANT_ID")
    mcp_server_url = os.getenv("MCP_SERVER_URL", "http://localhost:8000")
    redirect_uri = os.getenv("REDIRECT_URI", "http://localhost:8080/callback")
    scope = os.getenv("SCOPE", "api://mcp-server/.default")
    allow_http = os.getenv("MCP_SERVER_ALLOW_HTTP", "").lower() == "true"

    if not client_id or not client_secret or not tenant_id:
        logger.error(
            "missing_required_config",
            client_id=bool(client_id),
            client_secret=bool(client_secret),
            tenant_id=bool(tenant_id),
        )
        raise Exception("CLIENT_ID, CLIENT_SECRET, and TENANT_ID are required")

    logger.info(
        "client_starting",
        client_id=client_id,
        tenant_id=tenant_id,
        mcp_server_url=mcp_server_url,
        redirect_uri=redirect_uri,
        scope=scope,
        client_type="confidential",
    )

    # Create client
    client = MCPConfidentialClient(
        client_id=client_id,
        client_secret=client_secret,
        tenant_id=tenant_id,
        mcp_server_url=mcp_server_url,
        redirect_uri=redirect_uri,
        scope=scope,
        allow_http=allow_http,
    )

    try:
        # Step 1: Authorize and get token
        logger.info("=== Step 1: OAuth Authorization ===")
        access_token = await client.authorize()
        logger.info("access_token_acquired", token_length=len(access_token))

        # Step 2: Call MCP API endpoints
        logger.info("=== Step 2: MCP API Calls ===")

        # Health check (no auth required)
        health = await client.call_mcp_api("/health", send_token=False)
        logger.info("health_check", result=health)

        # Get current user info
        me = await client.call_mcp_api("/api/me")
        logger.info("current_user", result=me)

        # Success!
        logger.info("=== Client Flow Complete ===")
        logger.info(
            "summary",
            token_type=me.get("token_type"),
            identity=me.get("identity", {}).get("user_principal"),
            has_refresh_token=client.refresh_token is not None,
        )

    except Exception as e:
        logger.error("client_error", error=str(e), exc_info=True)
        raise


if __name__ == "__main__":
    asyncio.run(main())
