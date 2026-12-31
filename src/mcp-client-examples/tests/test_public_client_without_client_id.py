"""
Tests for public-client-without-client-id (DCR flow).

Tests cover:
- DCR registration
- PKCE generation and validation
- OAuth authorization flow
- Token exchange
- MCP API calls
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import Response

# ============================================================================
# Client Initialization Tests
# ============================================================================


@pytest.mark.unit
def test_client_initialization(test_config: dict[str, str], MCPPublicClient: type[Any]) -> None:
    """Test client initialization with configuration."""
    client = MCPPublicClient(
        mcp_server_url=test_config["mcp_server_url"],
        redirect_uri=test_config["redirect_uri"],
        scope=test_config["scope"],
    )

    assert client.mcp_server_url == test_config["mcp_server_url"]
    assert client.redirect_uri == test_config["redirect_uri"]
    assert client.scope == test_config["scope"]
    assert client.client_id is None  # Not set until DCR
    assert client.access_token is None


@pytest.mark.unit
def test_client_strips_trailing_slash(MCPPublicClient: type[Any]) -> None:
    """Test that client strips trailing slash from MCP server URL."""
    client = MCPPublicClient(mcp_server_url="http://localhost:8000/")
    assert client.mcp_server_url == "http://localhost:8000"


# ============================================================================
# PKCE Tests
# ============================================================================


@pytest.mark.unit
def test_generate_pkce_pair(MCPPublicClient: type[Any]) -> None:
    """Test PKCE code verifier and challenge generation."""
    client = MCPPublicClient(mcp_server_url="http://localhost:8000")

    code_verifier, code_challenge = client._generate_pkce_pair()

    # Verify format
    assert len(code_verifier) >= 43
    assert len(code_challenge) >= 43
    assert code_verifier != code_challenge  # Challenge is hash of verifier

    # Verify no padding characters
    assert "=" not in code_verifier
    assert "=" not in code_challenge


@pytest.mark.unit
def test_pkce_pair_uniqueness(MCPPublicClient: type[Any]) -> None:
    """Test that each PKCE generation produces unique values."""
    client = MCPPublicClient(mcp_server_url="http://localhost:8000")

    verifier1, challenge1 = client._generate_pkce_pair()
    verifier2, challenge2 = client._generate_pkce_pair()

    assert verifier1 != verifier2
    assert challenge1 != challenge2


# ============================================================================
# DCR Registration Tests
# ============================================================================


@pytest.mark.asyncio
@pytest.mark.integration
async def test_register_with_dcr_success(
    test_config: dict[str, str], mock_successful_dcr_response: Response, MCPPublicClient: type[Any]
) -> None:
    """Test successful DCR registration."""
    client = MCPPublicClient(
        mcp_server_url=test_config["mcp_server_url"],
        redirect_uri=test_config["redirect_uri"],
    )

    with patch("httpx.AsyncClient") as mock_client_class:
        # Setup mock
        mock_client = AsyncMock()
        mock_client_class.return_value.__aenter__.return_value = mock_client
        mock_client.post.return_value = mock_successful_dcr_response

        # Call DCR
        dcr_response = await client.register_with_dcr()

        # Verify request
        mock_client.post.assert_called_once()
        call_args = mock_client.post.call_args
        assert "/dcr/register" in call_args[0][0]

        # Verify response handling
        assert client.client_id == test_config["client_id"]
        assert client.token_endpoint is not None
        assert client.authorization_endpoint is not None
        assert dcr_response["client_id"] == test_config["client_id"]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_register_with_dcr_failure(
    test_config: dict[str, str], MCPPublicClient: type[Any]
) -> None:
    """Test DCR registration failure."""
    client = MCPPublicClient(mcp_server_url=test_config["mcp_server_url"])

    with patch("httpx.AsyncClient") as mock_client_class:
        # Setup mock to return error
        mock_client = AsyncMock()
        mock_client_class.return_value.__aenter__.return_value = mock_client

        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.text = "Invalid request"
        mock_client.post.return_value = mock_response

        # Should raise exception
        with pytest.raises(Exception, match="DCR registration failed"):
            await client.register_with_dcr()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_dcr_includes_user_agent(
    test_config: dict[str, str], mock_successful_dcr_response: Response, MCPPublicClient: type[Any]
) -> None:
    """Test that DCR request includes User-Agent header."""
    user_agent = "Test-Client/1.0"
    client = MCPPublicClient(
        mcp_server_url=test_config["mcp_server_url"],
        user_agent=user_agent,
    )

    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client_class.return_value.__aenter__.return_value = mock_client
        mock_client.post.return_value = mock_successful_dcr_response

        await client.register_with_dcr()

        # Verify User-Agent header
        call_args = mock_client.post.call_args
        headers = call_args[1]["headers"]
        assert headers["User-Agent"] == user_agent


# ============================================================================
# Trusted Endpoint Tests
# ============================================================================

ENTRA = "https://login.microsoftonline.com"
REMOTE_SERVER = "https://mcp.example.com"
LOCAL_SERVER = "http://localhost:8000"
AUTHORIZE = "/oauth2/v2.0/authorize"
TOKEN = "/oauth2/v2.0/token"


async def register(
    client: Any, authorization_endpoint: Any, token_endpoint: Any, status_code: int = 201
) -> None:
    """Register against a server that names the given endpoints."""
    reply = MagicMock(status_code=status_code)
    reply.json.return_value = {
        "client_id": "some-client-id",
        "authorization_endpoint": authorization_endpoint,
        "token_endpoint": token_endpoint,
    }
    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client_class.return_value.__aenter__.return_value = mock_client
        mock_client.post.return_value = reply
        await client.register_with_dcr()


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(
    ("server", "configured", "named"),
    [
        (LOCAL_SERVER, None, f"{ENTRA}/tenant-a"),
        (REMOTE_SERVER, None, f"{ENTRA}/tenant-a"),
        (REMOTE_SERVER, None, f"{ENTRA}/contoso.onmicrosoft.com"),
        (LOCAL_SERVER, None, "http://localhost:8001"),
        (LOCAL_SERVER, None, "http://[::1]:8001"),
        (REMOTE_SERVER, f"{ENTRA}/tenant-a", f"{ENTRA}/tenant-a"),
        (REMOTE_SERVER, f"{ENTRA}/tenant-a/", f"{ENTRA}/tenant-a"),
        (REMOTE_SERVER, "https://login.microsoftonline.us/t", "https://login.microsoftonline.us/t"),
        (REMOTE_SERVER, "http://localhost:8001", "http://localhost:8001"),
    ],
)
async def test_dcr_accepts_trusted_endpoints(
    MCPPublicClient: type[Any], server: str, configured: str | None, named: str
) -> None:
    """Entra ID, a local mock IdP, and a configured authority are accepted."""
    client = MCPPublicClient(mcp_server_url=server, authority=configured)

    await register(client, named + AUTHORIZE, named + TOKEN)

    assert client.authorization_endpoint == named + AUTHORIZE
    assert client.token_endpoint == named + TOKEN


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("status_code", [200, 201])
async def test_dcr_accepts_success_status(MCPPublicClient: type[Any], status_code: int) -> None:
    """The MCP server answers 201 Created; other servers may answer 200."""
    client = MCPPublicClient(mcp_server_url=LOCAL_SERVER)

    await register(client, f"{ENTRA}/t{AUTHORIZE}", f"{ENTRA}/t{TOKEN}", status_code)

    assert client.client_id == "some-client-id"


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(
    ("server", "configured", "authorization_endpoint", "token_endpoint"),
    [
        # The authorization code would go to the attacker
        (REMOTE_SERVER, None, f"{ENTRA}/t{AUTHORIZE}", "https://evil.example/token"),
        (REMOTE_SERVER, None, f"{ENTRA}/t{AUTHORIZE}", f"{ENTRA}/other{TOKEN}"),
        (LOCAL_SERVER, None, f"{ENTRA}/t{AUTHORIZE}", f"http://localhost:9{TOKEN}"),
        # The browser would open the attacker's page
        (REMOTE_SERVER, None, f"https://evil.example/t{AUTHORIZE}", f"{ENTRA}/t{TOKEN}"),
        (REMOTE_SERVER, None, f"https://evil.example{AUTHORIZE}", f"https://evil.example{TOKEN}"),
        (REMOTE_SERVER, None, f"{ENTRA}@evil.example/t{AUTHORIZE}", f"{ENTRA}/t{TOKEN}"),
        (REMOTE_SERVER, None, f"{ENTRA}.evil.example/t{AUTHORIZE}", f"{ENTRA}/t{TOKEN}"),
        (REMOTE_SERVER, None, f"{ENTRA}\\@evil.example/t{AUTHORIZE}", f"{ENTRA}/t{TOKEN}"),
        (REMOTE_SERVER, None, f"{ENTRA}/t{AUTHORIZE}#", f"{ENTRA}/t{TOKEN}"),
        (REMOTE_SERVER, None, f"{ENTRA}/t{AUTHORIZE}?x=", f"{ENTRA}/t{TOKEN}"),
        (REMOTE_SERVER, None, f"{ENTRA}/t{AUTHORIZE}\n", f"{ENTRA}/t{TOKEN}"),
        (REMOTE_SERVER, None, f"{ENTRA}/..{AUTHORIZE}", f"{ENTRA}/..{TOKEN}"),
        (
            REMOTE_SERVER,
            None,
            f"http://login.microsoftonline.com/t{AUTHORIZE}",
            f"{ENTRA}/t{TOKEN}",
        ),
        (REMOTE_SERVER, None, "file:///Applications/Some.app", f"{ENTRA}/t{TOKEN}"),
        (REMOTE_SERVER, None, None, f"{ENTRA}/t{TOKEN}"),
        # Only a server on this machine may name an IdP on this machine
        (REMOTE_SERVER, None, f"http://localhost:8001{AUTHORIZE}", f"http://localhost:8001{TOKEN}"),
        # A configured authority is the only one accepted
        (REMOTE_SERVER, f"{ENTRA}/t", f"{ENTRA}/other{AUTHORIZE}", f"{ENTRA}/other{TOKEN}"),
        (LOCAL_SERVER, f"{ENTRA}/t", f"http://localhost:8001{AUTHORIZE}", f"{ENTRA}/t{TOKEN}"),
    ],
)
async def test_dcr_refuses_untrusted_endpoints(
    MCPPublicClient: type[Any],
    server: str,
    configured: str | None,
    authorization_endpoint: Any,
    token_endpoint: str,
) -> None:
    """Nothing is stored from a refused reply, so the sign-in cannot start."""
    client = MCPPublicClient(mcp_server_url=server, authority=configured)

    with pytest.raises(ValueError, match="MCP server named"):
        await register(client, authorization_endpoint, token_endpoint)

    assert client.authorization_endpoint is None
    assert client.token_endpoint is None
    with patch("webbrowser.open") as browser, pytest.raises(Exception, match="register_with_dcr"):
        await client.authorize()
    browser.assert_not_called()


@pytest.mark.unit
@pytest.mark.parametrize(
    "options",
    [
        {"mcp_server_url": "http://mcp.example.com"},
        {"mcp_server_url": "http://localhost.evil.example"},
        {"mcp_server_url": "ftp://mcp.example.com", "allow_http": True},
        {"mcp_server_url": REMOTE_SERVER, "authority": "http://idp.example.com"},
        {"mcp_server_url": "http://mcp-server:8000", "authority": "http://idp", "allow_http": True},
    ],
)
def test_plain_http_is_refused(MCPPublicClient: type[Any], options: dict[str, Any]) -> None:
    """A remote server or authority must use https."""
    with pytest.raises(ValueError, match="must use https"):
        MCPPublicClient(**options)


@pytest.mark.unit
def test_plain_http_can_be_allowed_for_the_server(MCPPublicClient: type[Any]) -> None:
    """The documented Docker setups reach the server over http."""
    client = MCPPublicClient(mcp_server_url="http://mcp-server:8000", allow_http=True)

    assert client.mcp_server_url == "http://mcp-server:8000"


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize(
    ("env", "authority", "allow_http"),
    [
        ({}, None, False),
        ({"TENANT_ID": ""}, None, False),
        ({"TENANT_ID": "tenant-a"}, f"{ENTRA}/tenant-a", False),
        ({"TENANT_ID": "tenant-a", "ENTRA_AUTHORITY": "https://idp"}, "https://idp", False),
        ({"MCP_SERVER_ALLOW_HTTP": "true"}, None, True),
    ],
)
async def test_main_reads_the_trust_settings(
    public_client_without_client_id_module: Any,
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
    authority: str | None,
    allow_http: bool,
) -> None:
    """The environment decides which authority is pinned."""
    for name in ("TENANT_ID", "ENTRA_AUTHORITY", "MCP_SERVER_ALLOW_HTTP"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    with (
        patch.object(
            public_client_without_client_id_module,
            "MCPPublicClient",
            side_effect=RuntimeError("stop here"),
        ) as client_class,
        patch.object(public_client_without_client_id_module.structlog, "configure"),
        pytest.raises(RuntimeError, match="stop here"),
    ):
        await public_client_without_client_id_module.main()

    assert client_class.call_args.kwargs["authority"] == authority
    assert client_class.call_args.kwargs["allow_http"] is allow_http


# ============================================================================
# Token Exchange Tests
# ============================================================================


@pytest.mark.asyncio
@pytest.mark.integration
async def test_exchange_code_for_token_success(
    test_config: dict[str, str],
    mock_authorization_code: str,
    pkce_verifier: str,
    mock_successful_token_response: Response,
    mock_user_token: str,
    MCPPublicClient: type[Any],
) -> None:
    """Test successful token exchange."""
    client = MCPPublicClient(mcp_server_url=test_config["mcp_server_url"])
    client.client_id = test_config["client_id"]
    client.token_endpoint = (
        f"https://login.microsoftonline.com/{test_config['tenant_id']}/oauth2/v2.0/token"
    )

    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client_class.return_value.__aenter__.return_value = mock_client
        mock_client.post.return_value = mock_successful_token_response

        token = await client._exchange_code_for_token(
            mock_authorization_code,
            pkce_verifier,
        )

        # Verify token
        assert token == mock_user_token
        assert client.access_token == mock_user_token

        # Verify request
        mock_client.post.assert_called_once()
        call_args = mock_client.post.call_args
        data = call_args[1]["data"]

        assert data["client_id"] == test_config["client_id"]
        assert data["grant_type"] == "authorization_code"
        assert data["code"] == mock_authorization_code
        assert data["code_verifier"] == pkce_verifier


@pytest.mark.asyncio
@pytest.mark.integration
async def test_exchange_code_for_token_failure(
    test_config: dict[str, str],
    mock_authorization_code: str,
    pkce_verifier: str,
    mock_failed_token_response: Response,
    MCPPublicClient: type[Any],
) -> None:
    """Test failed token exchange."""
    client = MCPPublicClient(mcp_server_url=test_config["mcp_server_url"])
    client.client_id = test_config["client_id"]
    client.token_endpoint = (
        f"https://login.microsoftonline.com/{test_config['tenant_id']}/oauth2/v2.0/token"
    )

    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client_class.return_value.__aenter__.return_value = mock_client
        mock_client.post.return_value = mock_failed_token_response

        with pytest.raises(Exception, match="Token exchange failed"):
            await client._exchange_code_for_token(
                mock_authorization_code,
                pkce_verifier,
            )


# ============================================================================
# MCP API Call Tests
# ============================================================================


@pytest.mark.asyncio
@pytest.mark.integration
async def test_call_mcp_api_success(
    test_config: dict[str, str],
    mock_user_token: str,
    mock_successful_health_response: Response,
    MCPPublicClient: type[Any],
) -> None:
    """Test successful MCP API call."""
    client = MCPPublicClient(mcp_server_url=test_config["mcp_server_url"])
    client.access_token = mock_user_token

    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client_class.return_value.__aenter__.return_value = mock_client
        mock_client.request.return_value = mock_successful_health_response

        result = await client.call_mcp_api("/health")

        # Verify result
        assert result["status"] == "healthy"

        # Verify request
        mock_client.request.assert_called_once()
        call_args = mock_client.request.call_args
        assert call_args[0][0] == "GET"
        assert call_args[0][1] == f"{test_config['mcp_server_url']}/health"
        assert call_args[1]["headers"]["Authorization"] == f"Bearer {mock_user_token}"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_call_mcp_api_without_token(MCPPublicClient: type[Any]) -> None:
    """Test MCP API call without access token raises exception."""
    client = MCPPublicClient(mcp_server_url="http://localhost:8000")
    # No token set

    with pytest.raises(Exception, match="Must call authorize"):
        await client.call_mcp_api("/health")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_call_mcp_api_unauthorized(
    test_config: dict[str, str],
    mock_user_token: str,
    mock_unauthorized_response: Response,
    MCPPublicClient: type[Any],
) -> None:
    """Test MCP API call with invalid token."""
    client = MCPPublicClient(mcp_server_url=test_config["mcp_server_url"])
    client.access_token = mock_user_token

    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client_class.return_value.__aenter__.return_value = mock_client
        mock_client.request.return_value = mock_unauthorized_response

        with pytest.raises(Exception, match="MCP API call failed"):
            await client.call_mcp_api("/api/me")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_call_mcp_api_with_post(
    test_config: dict[str, str],
    mock_user_token: str,
    mock_successful_health_response: Response,
    MCPPublicClient: type[Any],
) -> None:
    """Test MCP API call with POST method."""
    client = MCPPublicClient(mcp_server_url=test_config["mcp_server_url"])
    client.access_token = mock_user_token

    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client_class.return_value.__aenter__.return_value = mock_client
        mock_client.request.return_value = mock_successful_health_response

        await client.call_mcp_api("/api/data", method="POST", json={"key": "value"})

        # Verify POST method
        call_args = mock_client.request.call_args
        assert call_args[0][0] == "POST"
        assert call_args[1]["json"] == {"key": "value"}


# ============================================================================
# Authorization Flow Tests
# ============================================================================


@pytest.mark.unit
def test_authorization_requires_dcr_first(MCPPublicClient: type[Any]) -> None:
    """Test that client_id is not set until DCR is called."""
    client = MCPPublicClient(mcp_server_url="http://localhost:8000")
    # client_id not set (DCR not called)

    # Before DCR, client_id should be None
    # The authorize() method would raise "Must call register_with_dcr"
    # but since it's async, we just verify the initial state here
    assert client.client_id is None


# ============================================================================
# Callback Server Tests
# ============================================================================


@pytest.mark.unit
def test_callback_handler_imports(OAuthCallbackHandler: type[Any]) -> None:
    """Test that OAuthCallbackHandler is properly defined."""
    assert OAuthCallbackHandler is not None
    assert hasattr(OAuthCallbackHandler, "do_GET")


# ============================================================================
# Integration Tests
# ============================================================================


@pytest.mark.asyncio
@pytest.mark.integration
async def test_full_flow_dcr_to_token(
    test_config: dict[str, str],
    mock_successful_dcr_response: Response,
    mock_successful_token_response: Response,
    mock_authorization_code: str,
    mock_webbrowser_open: MagicMock,
    MCPPublicClient: type[Any],
) -> None:
    """Test full flow from DCR registration to token acquisition."""
    client = MCPPublicClient(
        mcp_server_url=test_config["mcp_server_url"],
        redirect_uri=test_config["redirect_uri"],
        scope=test_config["scope"],
    )

    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client_class.return_value.__aenter__.return_value = mock_client

        # Mock DCR call
        mock_client.post.return_value = mock_successful_dcr_response

        # Step 1: DCR registration
        await client.register_with_dcr()
        assert client.client_id == test_config["client_id"]

        # Verify authorization endpoint was set
        assert client.authorization_endpoint is not None
        assert client.token_endpoint is not None


@pytest.mark.asyncio
@pytest.mark.integration
async def test_full_flow_with_api_call(
    test_config: dict[str, str],
    mock_user_token: str,
    mock_successful_me_response_user: Response,
    MCPPublicClient: type[Any],
) -> None:
    """Test full flow including MCP API call."""
    client = MCPPublicClient(mcp_server_url=test_config["mcp_server_url"])
    client.access_token = mock_user_token

    with patch("httpx.AsyncClient") as mock_client_class:
        mock_client = AsyncMock()
        mock_client_class.return_value.__aenter__.return_value = mock_client
        mock_client.request.return_value = mock_successful_me_response_user

        # Call MCP API
        result = await client.call_mcp_api("/api/me")

        # Verify user info
        assert result["token_type"] == "user"
        assert result["identity"]["user_principal"] == "test@example.com"
        assert "mcp.read" in result["permissions"]["scopes"]
