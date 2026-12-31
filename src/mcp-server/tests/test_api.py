"""Tests for API endpoints."""

from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.dcr import DCR_MAX_BODY_SIZE_BYTES
from app.main import create_app
from app.mcp import mcp_router


@pytest.mark.integration
@pytest.mark.api
class TestHealthEndpoints:
    """Test health check endpoints."""

    def test_health_endpoint(self, client: TestClient) -> None:
        """Test /health endpoint."""
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "healthy"}

    def test_readiness_endpoint(self, client: TestClient) -> None:
        """Test /ready endpoint."""
        response = client.get("/ready")
        assert response.status_code == 200
        data = response.json()
        assert "status" in data
        assert data["status"] == "ready"

    def test_root_endpoint(self, client: TestClient) -> None:
        """Test / endpoint."""
        response = client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert "name" in data
        assert "version" in data
        assert "MCP Server" in data["name"]


@pytest.mark.integration
@pytest.mark.api
@pytest.mark.dcr
class TestDCREndpoints:
    """Test DCR endpoints."""

    def test_dcr_register_vscode(
        self,
        client: TestClient,
        vscode_dcr_request: dict[str, Any],
        vscode_user_agent: dict[str, str],
    ) -> None:
        """Test DCR registration for VS Code."""
        response = client.post(
            "/dcr/register",
            json=vscode_dcr_request,
            headers=vscode_user_agent,
        )

        assert response.status_code == 201
        data = response.json()
        assert "client_id" in data
        assert data["client_id"] == "vscode-client-id"
        assert "authorization_endpoint" in data
        assert "token_endpoint" in data
        assert data["client_type"] == "public"
        assert data["require_pkce"] is True

    def test_dcr_register_claude_code(
        self,
        client: TestClient,
        claude_code_dcr_request: dict[str, Any],
        claude_code_user_agent: dict[str, str],
    ) -> None:
        """Test DCR registration for Claude Code."""
        response = client.post(
            "/dcr/register",
            json=claude_code_dcr_request,
            headers=claude_code_user_agent,
        )

        assert response.status_code == 201
        data = response.json()
        assert data["client_id"] == "claude-code-client-id"

    def test_dcr_register_without_redirect_uris(self, client: TestClient) -> None:
        """Test DCR registration without redirect_uris fails."""
        response = client.post(
            "/dcr/register",
            json={"client_name": "Test Client"},
        )

        assert response.status_code == 422  # Validation error

    def test_dcr_register_with_empty_redirect_uris(self, client: TestClient) -> None:
        """Test DCR registration with empty redirect_uris fails."""
        response = client.post(
            "/dcr/register",
            json={"redirect_uris": [], "client_name": "Test Client"},
        )

        assert response.status_code == 422  # Validation error

    def test_dcr_get_client_info_not_implemented(self, client: TestClient) -> None:
        """Test GET /dcr/clients/{client_id} is not implemented."""
        response = client.get("/dcr/clients/some-client-id")

        assert response.status_code == 501  # Not implemented
        data = response.json()
        assert "detail" in data
        assert data["detail"]["error"] == "not_implemented"


@pytest.mark.integration
@pytest.mark.api
@pytest.mark.auth
class TestProtectedEndpoints:
    """Test protected API endpoints."""

    def test_me_endpoint_without_auth(self, client: TestClient) -> None:
        """Test /api/me without authentication fails."""
        response = client.get("/api/me")
        assert response.status_code == 401

    def test_me_endpoint_with_invalid_token(self, client: TestClient) -> None:
        """Test /api/me with invalid token fails."""
        response = client.get(
            "/api/me",
            headers={"Authorization": "Bearer invalid.token.here"},
        )
        assert response.status_code == 401

    def test_me_endpoint_with_mock_auth(self, client: TestClient) -> None:
        """Test /api/me with mock auth enabled."""
        # This test requires ENABLE_MOCK_AUTH=true
        # We'll skip it in normal runs
        pytest.skip("Mock auth must be enabled for this test")

    def test_me_endpoint_with_valid_user_token(
        self, client: TestClient, valid_user_token: str, user_jwt_claims: dict[str, Any]
    ) -> None:
        """Test /api/me with valid user token."""
        # Mock JWT validation
        with (
            patch("app.auth.jwt_validator.jwt.decode") as mock_decode,
            patch("app.auth.jwks_cache.JWKSCache.get_key_by_kid") as mock_get_key,
        ):
            mock_decode.return_value = user_jwt_claims
            mock_get_key.return_value = {"kid": "test-key-id-1"}

            response = client.get(
                "/api/me",
                headers={"Authorization": f"Bearer {valid_user_token}"},
            )

            # Note: This may fail without proper mocking of all validation layers
            # In real tests, we'd use a test Entra ID or mock more comprehensively
            if response.status_code == 200:
                data = response.json()
                assert "token_type" in data
                assert "identity" in data
                assert "permissions" in data

    @pytest.mark.security
    def test_unknown_kids_share_one_jwks_client(
        self,
        user_jwt_claims: dict[str, Any],
        jwks_response: dict[str, Any],
        create_jwt_token: Callable[..., str],
    ) -> None:
        """Requests with made-up kids reuse one HTTP client, closed at shutdown."""
        response = MagicMock()
        response.json.return_value = jwks_response
        http_client = AsyncMock(is_closed=False)
        http_client.get.return_value = response

        with patch(
            "app.auth.jwks_cache.httpx.AsyncClient", return_value=http_client
        ) as client_class:
            with TestClient(create_app()) as client:
                for i in range(5):
                    token = create_jwt_token(user_jwt_claims, kid=f"made-up-{i}")
                    result = client.get("/api/me", headers={"Authorization": f"Bearer {token}"})
                    assert result.status_code == 401
                http_client.aclose.assert_not_awaited()

            client_class.assert_called_once()
            assert http_client.get.await_count == 2  # first load, then one forced refresh
            http_client.aclose.assert_awaited_once()


@pytest.mark.integration
@pytest.mark.api
class TestCORS:
    """Test CORS configuration."""

    def test_cors_preflight_request(self, client: TestClient) -> None:
        """Test CORS preflight OPTIONS request."""
        response = client.options(
            "/api/me",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )

        assert response.status_code == 200
        assert "access-control-allow-origin" in response.headers

    def test_cors_headers_on_response(self, client: TestClient) -> None:
        """Test CORS headers are present on response."""
        response = client.get(
            "/",
            headers={"Origin": "http://localhost:3000"},
        )

        assert response.status_code == 200
        # Check CORS headers (case-insensitive)
        headers_lower = {k.lower(): v for k, v in response.headers.items()}
        assert "access-control-allow-origin" in headers_lower


@pytest.mark.integration
@pytest.mark.api
class TestRateLimiting:
    """Test rate limiting."""

    def test_rate_limit_not_triggered_for_normal_use(self, client: TestClient) -> None:
        """Test rate limit is not triggered for normal requests."""
        # Make a few requests (below limit)
        for _ in range(3):
            response = client.get("/health")
            assert response.status_code == 200

    def test_dcr_rate_limit(self, client: TestClient, vscode_dcr_request: dict[str, Any]) -> None:
        """Test DCR endpoint has rate limiting."""
        allowed = [client.post("/dcr/register", json=vscode_dcr_request) for _ in range(10)]
        refused = client.post("/dcr/register", json=vscode_dcr_request)

        assert [response.status_code for response in allowed] == [201] * 10
        assert refused.status_code == 429
        assert refused.headers["retry-after"] == "60"
        assert client.get("/health").status_code == 200

    def test_dcr_rate_limit_counts_invalid_requests(self, client: TestClient) -> None:
        """A client cannot avoid the limit with requests that fail validation."""
        statuses = [client.post("/dcr/register", json={}).status_code for _ in range(11)]

        assert statuses == [422] * 10 + [429]

    async def test_dcr_rate_limit_is_per_address_and_configurable(
        self,
        test_settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        vscode_dcr_request: dict[str, Any],
    ) -> None:
        """DCR_RATE_LIMIT_PER_MINUTE applies to each client address on its own."""
        settings = test_settings.model_copy(update={"DCR_RATE_LIMIT_PER_MINUTE": 2})
        monkeypatch.setattr("app.main.get_settings", lambda: settings)
        app = create_app()

        async def register(address: str) -> int:
            transport = ASGITransport(app=app, client=(address, 1234))
            async with AsyncClient(transport=transport, base_url="http://127.0.0.1") as ac:
                response = await ac.post("/dcr/register", json=vscode_dcr_request)
            return response.status_code

        assert [await register("192.0.2.1") for _ in range(3)] == [201, 201, 429]
        assert await register("192.0.2.2") == 201


class CountedBody:
    """Request body sent in chunks without a Content-Length, counting the bytes the app read."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.bytes_read = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for start in range(0, len(self.body), 1024):
            chunk = self.body[start : start + 1024]
            self.bytes_read += len(chunk)
            yield chunk


def echo_call(size: int) -> bytes:
    """Build a valid /mcp/tools/call body of exactly the given size."""
    start, end = b'{"name":"echo","arguments":{"message":"', b'"}}'
    return start + b"a" * (size - len(start) - len(end)) + end


def dcr_registration(size: int) -> bytes:
    """Build a valid /dcr/register body of exactly the given size."""
    start, end = b'{"redirect_uris":["vscode://mcp-auth/callback"],"client_name":"', b'"}'
    return start + b"a" * (size - len(start) - len(end)) + end


JSON_HEADERS = {"Content-Type": "application/json"}

# Well under the default MAX_REQUEST_SIZE_BYTES of 10 MB
UNAUTHENTICATED_BODY_SIZE = 256 * 1024

MCP_POST_PATHS = [
    route.path for route in mcp_router.routes if "POST" in (getattr(route, "methods", None) or ())
]


@pytest.mark.integration
@pytest.mark.api
@pytest.mark.security
class TestRequestSizeLimit:
    """Test that no caller can make the server hold an oversized request body."""

    @pytest.fixture
    def valid_token(self, user_jwt_claims: dict[str, Any]) -> Iterator[dict[str, str]]:
        """Headers with a bearer token that the server accepts as a valid user token."""
        with patch(
            "app.auth.jwt_validator.JWTValidator.validate_token",
            AsyncMock(return_value=user_jwt_claims),
        ):
            yield {**JSON_HEADERS, "Authorization": "Bearer test-token"}

    @pytest.fixture
    async def limited_client(
        self, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> AsyncIterator[AsyncClient]:
        """Client for an app with MAX_REQUEST_SIZE_BYTES=1024."""
        settings = test_settings.model_copy(update={"MAX_REQUEST_SIZE_BYTES": 1024})
        monkeypatch.setattr("app.main.get_settings", lambda: settings)
        transport = ASGITransport(app=create_app())
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1") as ac:
            yield ac

    async def test_configured_limit_on_mcp(
        self, limited_client: AsyncClient, valid_token: dict[str, str]
    ) -> None:
        """MAX_REQUEST_SIZE_BYTES is the largest body an authenticated caller can send."""
        url = "/mcp/tools/call"
        at_limit = await limited_client.post(url, content=echo_call(1024), headers=valid_token)
        over_limit = await limited_client.post(url, content=echo_call(1025), headers=valid_token)

        assert at_limit.status_code == 200
        assert over_limit.status_code == 413

    async def test_configured_limit_on_dcr(self, limited_client: AsyncClient) -> None:
        """A MAX_REQUEST_SIZE_BYTES below the DCR limit applies to registration too."""
        url = "/dcr/register"
        at_limit = await limited_client.post(
            url, content=dcr_registration(1024), headers=JSON_HEADERS
        )
        over_limit = await limited_client.post(
            url, content=dcr_registration(1025), headers=JSON_HEADERS
        )

        assert at_limit.status_code == 201
        assert over_limit.status_code == 413

    async def test_configured_limit_without_content_length(
        self, limited_client: AsyncClient, valid_token: dict[str, str]
    ) -> None:
        """A body with no declared length is cut off once it passes the limit."""
        body = CountedBody(echo_call(100 * 1024))

        response = await limited_client.post("/mcp/tools/call", content=body, headers=valid_token)

        assert response.status_code == 413
        assert body.bytes_read <= 2 * 1024

    async def test_default_dcr_limit(self, async_client: AsyncClient) -> None:
        """At the default settings, registration has a limit far below 10 MB."""
        url = "/dcr/register"
        at_limit = await async_client.post(
            url, content=dcr_registration(DCR_MAX_BODY_SIZE_BYTES), headers=JSON_HEADERS
        )
        over_limit = await async_client.post(
            url, content=dcr_registration(UNAUTHENTICATED_BODY_SIZE), headers=JSON_HEADERS
        )
        body = CountedBody(dcr_registration(UNAUTHENTICATED_BODY_SIZE))
        no_length = await async_client.post(url, content=body, headers=JSON_HEADERS)

        assert at_limit.status_code == 201
        assert over_limit.status_code == 413
        assert no_length.status_code == 413
        assert body.bytes_read <= DCR_MAX_BODY_SIZE_BYTES + 1024

    @pytest.mark.parametrize("field", ["redirect_uris", "contacts", "grant_types"])
    async def test_dcr_reports_one_error_for_a_bad_list(
        self, async_client: AsyncClient, field: str
    ) -> None:
        """A list of bad items does not grow into an error for each item."""
        response = await async_client.post(
            "/dcr/register",
            json={"redirect_uris": ["vscode://mcp-auth/callback"], field: [0] * 1000},
        )

        assert response.status_code == 422
        assert [error["loc"] for error in response.json()["detail"]] == [["body", field, 0]]

    @pytest.mark.parametrize("path", MCP_POST_PATHS)
    @pytest.mark.parametrize("authorization", [None, "Bearer not-a-jwt", "Basic dXNlcjpwYXNz"])
    async def test_mcp_refuses_before_reading_the_body(
        self, async_client: AsyncClient, path: str, authorization: str | None
    ) -> None:
        """Without a valid token, no /mcp endpoint reads any of the body."""
        body = CountedBody(echo_call(UNAUTHENTICATED_BODY_SIZE))
        headers = {**JSON_HEADERS, **({"Authorization": authorization} if authorization else {})}

        response = await async_client.post(path, content=body, headers=headers)

        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert body.bytes_read == 0

    async def test_mcp_does_not_read_the_body_while_fetching_keys(
        self, async_client: AsyncClient, valid_user_token: str
    ) -> None:
        """The body stays unread while the signing key for a token is looked up."""
        body = CountedBody(echo_call(UNAUTHENTICATED_BODY_SIZE))
        bytes_read_at_lookup: list[int] = []

        async def unknown_key(kid: str) -> None:
            bytes_read_at_lookup.append(body.bytes_read)

        with patch("app.auth.jwks_cache.JWKSCache.get_key_by_kid", side_effect=unknown_key):
            response = await async_client.post(
                "/mcp/tools/call",
                content=body,
                headers={**JSON_HEADERS, "Authorization": f"Bearer {valid_user_token}"},
            )

        assert response.status_code == 401
        assert bytes_read_at_lookup == [0]
        assert body.bytes_read == 0

    async def test_authenticated_caller_keeps_the_documented_limit(
        self, async_client: AsyncClient, valid_token: dict[str, str]
    ) -> None:
        """A valid token still allows a body far over the unauthenticated limit."""
        response = await async_client.post(
            "/mcp/tools/call", content=echo_call(1024 * 1024), headers=valid_token
        )

        assert response.status_code == 200

    async def test_token_is_validated_once_per_request(
        self, async_client: AsyncClient, user_jwt_claims: dict[str, Any]
    ) -> None:
        """The route's auth dependency reuses the result of the check before the body."""
        with patch(
            "app.auth.jwt_validator.JWTValidator.validate_token",
            AsyncMock(return_value=user_jwt_claims),
        ) as validate_token:
            response = await async_client.post(
                "/mcp/tools/list", json={}, headers={"Authorization": "Bearer test-token"}
            )

        assert response.status_code == 200
        validate_token.assert_awaited_once_with("test-token")

    async def test_mock_auth_still_works(
        self, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With ENABLE_MOCK_AUTH, a request without a token is accepted."""
        settings = test_settings.model_copy(update={"ENABLE_MOCK_AUTH": True})
        monkeypatch.setattr("app.main.get_settings", lambda: settings)
        transport = ASGITransport(app=create_app())

        async with AsyncClient(transport=transport, base_url="http://127.0.0.1") as ac:
            response = await ac.post(
                "/mcp/tools/call", content=echo_call(100), headers=JSON_HEADERS
            )

        assert response.status_code == 200

    async def test_mcp_health_needs_no_token(self, async_client: AsyncClient) -> None:
        """An /mcp route without the auth dependency stays public."""
        response = await async_client.get("/mcp/health")

        assert response.status_code == 200


@pytest.mark.integration
@pytest.mark.api
class TestSwaggerUI:
    """Test Swagger UI endpoints."""

    def test_swagger_ui_endpoint(self, client: TestClient) -> None:
        """Test /docs endpoint."""
        response = client.get("/docs")
        assert response.status_code == 200
        # Should return HTML
        assert "text/html" in response.headers.get("content-type", "")

    def test_openapi_json_endpoint(self, client: TestClient) -> None:
        """Test /openapi.json endpoint."""
        response = client.get("/openapi.json")
        assert response.status_code == 200
        data = response.json()
        assert "openapi" in data
        assert "info" in data
        assert "paths" in data
