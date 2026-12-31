"""Tests that all clients handle callbacks, responses and server URLs they cannot trust."""

import socket
import threading
import time
from collections.abc import Callable
from types import ModuleType
from typing import Any
from unittest.mock import patch
from urllib.parse import urlencode

import httpx
import pytest

STATE = "expected-state"
TERMINAL_ESCAPE = "\x1b[2J\n2026-01-01 [info] token_acquired"
REMOTE_HTTP = "http://mcp.example.com"
INTERACTIVE = ["without-client-id", "with-client-id", "confidential"]

real_async_client = httpx.AsyncClient


@pytest.fixture
def module(request: pytest.FixtureRequest) -> ModuleType:
    """The client module under test."""
    fixtures = {
        "without-client-id": "public_client_without_client_id_module",
        "with-client-id": "public_client_with_client_id_module",
        "confidential": "confidential_client_module",
        "service-principal": "service_principal_module",
    }
    return request.getfixturevalue(fixtures[request.param])


@pytest.fixture
def make_client(module: ModuleType) -> Callable[..., Any]:
    """Create the module's client with valid settings, changed by keyword arguments."""

    def make(**options: Any) -> Any:
        settings: dict[str, Any] = {"mcp_server_url": "http://localhost:8000"}
        if hasattr(module, "MCPPublicClient"):
            client_class = module.MCPPublicClient
        else:
            settings |= {"client_id": "id", "tenant_id": "tenant"}
            if hasattr(module, "MCPPublicClientWithCreds"):
                client_class = module.MCPPublicClientWithCreds
            else:
                settings["client_secret"] = "test-secret"
                client_class = (
                    getattr(module, "MCPConfidentialClient", None)
                    or module.MCPServicePrincipalClient
                )
        return client_class(**(settings | options))

    return make


all_clients = pytest.mark.parametrize("module", [*INTERACTIVE, "service-principal"], indirect=True)
interactive_clients = pytest.mark.parametrize("module", INTERACTIVE, indirect=True)


class SignIn:
    """A client that waits for its callback in a thread."""

    def __init__(self, client: Any, port: int, timeout: float) -> None:
        self.base_url = f"http://localhost:{port}"
        self.result: Any = None
        self.thread = threading.Thread(target=self._run, args=(client, timeout), daemon=True)
        self.thread.start()

    def _run(self, client: Any, timeout: float) -> None:
        try:
            self.result = client._start_callback_server(STATE, timeout=timeout)
        except Exception as error:
            self.result = error

    def get(self, path: str = "/callback", **params: str) -> httpx.Response:
        """Send a request to the callback server, once it listens."""
        for _ in range(100):
            try:
                return httpx.get(f"{self.base_url}{path}?{urlencode(params)}", trust_env=False)
            except httpx.ConnectError:
                time.sleep(0.02)
        raise AssertionError("the callback server did not start")

    def finish(self) -> Any:
        """Wait for the code or exception."""
        self.thread.join(10)
        assert not self.thread.is_alive()
        return self.result


@pytest.fixture
def sign_in(make_client: Callable[..., Any]) -> Callable[..., SignIn]:
    """Start waiting for a callback on a free port."""

    def start(timeout: float = 10) -> SignIn:
        with socket.socket() as sock:
            sock.bind(("localhost", 0))
            port = sock.getsockname()[1]
        client = make_client(redirect_uri=f"http://localhost:{port}/callback")
        return SignIn(client, port, timeout)

    return start


@interactive_clients
def test_callback_returns_the_code(sign_in: Callable[..., SignIn]) -> None:
    """The callback of the sign-in in progress is accepted."""
    waiting = sign_in()

    response = waiting.get(code="the-code", state=STATE)

    assert response.status_code == 200
    assert "Authentication successful" in response.text
    assert waiting.finish() == "the-code"


@interactive_clients
@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/callback", {"error": "access_denied", "error_description": "<script>x</script>"}),
        ("/callback", {"error": "access_denied", "state": "wrong"}),
        ("/callback", {"code": "attacker-code", "state": "wrong"}),
        ("/callback", {"code": "attacker-code"}),
        ("/callback", {"code": "attacker-code", "state": "é"}),
        ("/other", {"code": "attacker-code", "state": STATE}),
        ("/callback", {"state": STATE}),
    ],
)
def test_other_requests_do_not_end_the_sign_in(
    sign_in: Callable[..., SignIn], path: str, params: dict[str, str]
) -> None:
    """A request from another page is refused, and the real callback still works after it."""
    waiting = sign_in()

    response = waiting.get(path, **params)

    assert response.status_code == 400
    assert "Invalid callback" in response.text
    assert "script" not in response.text
    waiting.get(code="the-code", state=STATE)
    assert waiting.finish() == "the-code"


@interactive_clients
def test_callback_error_is_not_copied_into_the_page_or_terminal(
    sign_in: Callable[..., SignIn], capsys: pytest.CaptureFixture[str]
) -> None:
    """Error values reach the terminal escaped, and the page not at all."""
    waiting = sign_in()

    response = waiting.get(
        error=f"bad{TERMINAL_ESCAPE}",
        error_description=f"<script>alert(1)</script>{TERMINAL_ESCAPE}",
        state=STATE,
    )
    error = waiting.finish()

    assert response.status_code == 400
    assert "script" not in response.text
    assert response.headers["content-security-policy"] == "default-src 'none'"
    assert "unknown_error" in str(error)
    assert str(error).isprintable()
    assert "\x1b[2J" not in capsys.readouterr().out


@interactive_clients
def test_callback_error_code_is_reported(sign_in: Callable[..., SignIn]) -> None:
    """A normal OAuth error stays readable."""
    waiting = sign_in()

    waiting.get(error="access_denied", error_description="AADSTS65004: declined", state=STATE)

    assert str(waiting.finish()) == "OAuth error: access_denied: 'AADSTS65004: declined'"


@interactive_clients
def test_waiting_for_a_callback_ends(sign_in: Callable[..., SignIn]) -> None:
    """The client does not wait forever."""
    assert isinstance(sign_in(timeout=0.2).finish(), TimeoutError)


@all_clients
@pytest.mark.parametrize("url", [REMOTE_HTTP, "http://localhost.example.com", "ftp://localhost"])
def test_plain_http_to_another_machine_is_refused(
    make_client: Callable[..., Any], url: str
) -> None:
    """The access token must not cross the network in the clear."""
    with pytest.raises(ValueError, match="must use https"):
        make_client(mcp_server_url=url)


@all_clients
def test_allowed_server_urls(make_client: Callable[..., Any]) -> None:
    """Https, this machine, and http that the user allowed are accepted."""
    for url in ("https://mcp.example.com", "http://127.0.0.1:8000", "http://[::1]:8000"):
        make_client(mcp_server_url=url)
    make_client(mcp_server_url=REMOTE_HTTP, allow_http=True)


@pytest.fixture
def server(make_client: Callable[..., Any]) -> Callable[..., Any]:
    """Create a client with a token whose requests all get the given response."""

    def start(response: httpx.Response, **options: Any) -> tuple[Any, list[Any], Any]:
        requests: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return response

        def create(**kwargs: Any) -> httpx.AsyncClient:
            return real_async_client(transport=httpx.MockTransport(handle), **kwargs)

        client = make_client(**options)
        client.access_token = "the-token"
        client.token_expires_at = time.time() + 3600
        client.refresh_token = "the-refresh-token"
        client.token_endpoint = "https://login.example/token"
        return client, requests, patch("httpx.AsyncClient", side_effect=create)

    return start


@all_clients
async def test_error_bodies_are_escaped_and_shortened(
    server: Callable[..., Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """A server's error response cannot control the terminal, forge log lines or flood them."""
    response = httpx.Response(500, text=TERMINAL_ESCAPE + "x" * 100_000)
    client, _, patched = server(response)
    calls = {
        "call_mcp_api": ("/api/me",),
        "register_with_dcr": (),
        "_exchange_code_for_token": ("code", "verifier"),
        "refresh_access_token": (),
        "acquire_token": (),
    }

    tried = 0
    with patched:
        for name, arguments in calls.items():
            method = getattr(client, name, None)
            if method is None:
                continue
            tried += 1
            with pytest.raises(Exception, match="failed: HTTP 500") as caught:
                await method(*arguments)
            assert str(caught.value).isprintable()
            assert len(str(caught.value)) < 700

    assert tried >= 2
    output = capsys.readouterr().out
    assert "\x1b[2J" not in output
    assert "\n2026-01-01 [info] token_acquired" not in output


@all_clients
async def test_token_is_sent_only_where_it_is_needed(server: Callable[..., Any]) -> None:
    """The health endpoint is public, so it does not get the token."""
    client, requests, patched = server(httpx.Response(200, json={}))

    with patched:
        await client.call_mcp_api("/health", send_token=False)
        await client.call_mcp_api("/api/me")

    assert "authorization" not in requests[0].headers
    assert requests[1].headers["authorization"] == "Bearer the-token"


@all_clients
@pytest.mark.parametrize(
    ("url", "uses_proxy"), [("http://localhost:8000", False), ("https://mcp.example.com", True)]
)
async def test_proxy_settings_apply_only_to_https(
    server: Callable[..., Any], url: str, uses_proxy: bool
) -> None:
    """A proxy could read the token in an http request, but only tunnels https."""
    client, _, patched = server(httpx.Response(200, json={}), mcp_server_url=url)

    with patched as client_class:
        await client.call_mcp_api("/api/me")

    assert client_class.call_args.kwargs["trust_env"] is uses_proxy


@all_clients
def test_logged_values_are_escaped(module: ModuleType) -> None:
    """Values from a successful response are escaped too."""
    values = {"event": "token_acquired", "token_type": TERMINAL_ESCAPE, "expires_in": 1}

    escaped = module._escape_log_values(None, "info", values)

    assert escaped == values | {"token_type": repr(TERMINAL_ESCAPE)}
