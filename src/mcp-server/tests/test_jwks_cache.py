"""Tests for JWKS cache module."""

import asyncio
import time
from collections.abc import Iterator
from datetime import UTC
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.auth.jwks_cache import (
    FAILED_FETCH_RETRY_SECONDS,
    FORCED_REFRESH_MIN_INTERVAL_SECONDS,
    STALE_JWKS_GRACE_SECONDS,
    JWKSCache,
)
from app.config import Settings
from app.utils.exceptions import JWKSError


@pytest.mark.unit
@pytest.mark.jwt
class TestJWKSCache:
    """Test JWKSCache class."""

    @pytest.fixture
    def jwks_cache(self, mock_settings: Settings) -> JWKSCache:
        """Create JWKS cache instance."""
        return JWKSCache(mock_settings)

    @pytest.mark.asyncio
    async def test_get_jwks_fetches_on_first_call(
        self, jwks_cache: JWKSCache, jwks_response: dict[str, Any]
    ) -> None:
        """Test JWKS is fetched on first call."""
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = jwks_response
            mock_client.get.return_value = mock_response
            mock_client.__aenter__.return_value = mock_client
            mock_client.__aexit__.return_value = AsyncMock()
            mock_client_class.return_value = mock_client

            result = await jwks_cache.get_jwks()

            assert result == jwks_response
            assert "keys" in result
            mock_client.get.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_jwks_returns_cached_on_second_call(
        self, jwks_cache: JWKSCache, jwks_response: dict[str, Any]
    ) -> None:
        """Test JWKS is returned from cache on second call."""
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = jwks_response
            mock_client.get.return_value = mock_response
            mock_client.__aenter__.return_value = mock_client
            mock_client.__aexit__.return_value = AsyncMock()
            mock_client_class.return_value = mock_client

            # First call
            result1 = await jwks_cache.get_jwks()
            # Second call (should be cached)
            result2 = await jwks_cache.get_jwks()

            assert result1 == result2
            # Should only fetch once
            mock_client.get.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_jwks_force_refresh(
        self, jwks_cache: JWKSCache, jwks_response: dict[str, Any]
    ) -> None:
        """Test force_refresh bypasses cache."""
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = jwks_response
            mock_client.get.return_value = mock_response
            mock_client.__aenter__.return_value = mock_client
            mock_client.__aexit__.return_value = AsyncMock()
            mock_client_class.return_value = mock_client

            # First call
            await jwks_cache.get_jwks()
            # Force refresh
            await jwks_cache.get_jwks(force_refresh=True)

            # Should fetch twice
            assert mock_client.get.call_count == 2

    @pytest.mark.asyncio
    async def test_get_jwks_handles_http_error(self, jwks_cache: JWKSCache) -> None:
        """Test JWKS fetch handles HTTP errors."""
        with patch.object(jwks_cache, "_fetch_jwks", new_callable=AsyncMock) as mock_fetch:
            mock_fetch.side_effect = JWKSError(
                "Failed to fetch JWKS: HTTP 500",
                details={"jwks_url": jwks_cache.jwks_url, "status_code": 500},
            )

            with pytest.raises(JWKSError) as exc_info:
                await jwks_cache.get_jwks()

            assert "Failed to fetch JWKS" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_jwks_handles_invalid_structure(self, jwks_cache: JWKSCache) -> None:
        """Test JWKS fetch handles invalid structure."""
        with patch.object(jwks_cache, "_fetch_jwks", new_callable=AsyncMock) as mock_fetch:
            mock_fetch.side_effect = JWKSError(
                "Invalid JWKS structure: missing or invalid 'keys' field",
                details={"jwks_url": jwks_cache.jwks_url},
            )

            with pytest.raises(JWKSError) as exc_info:
                await jwks_cache.get_jwks()

            assert "Invalid JWKS structure" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_jwks_handles_empty_keys(self, jwks_cache: JWKSCache) -> None:
        """Test JWKS fetch handles empty keys array."""
        with patch.object(jwks_cache, "_fetch_jwks", new_callable=AsyncMock) as mock_fetch:
            mock_fetch.side_effect = JWKSError(
                "JWKS contains no keys", details={"jwks_url": jwks_cache.jwks_url}
            )

            with pytest.raises(JWKSError) as exc_info:
                await jwks_cache.get_jwks()

            assert "JWKS contains no keys" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_key_by_kid_returns_key(
        self, jwks_cache: JWKSCache, jwks_response: dict[str, Any]
    ) -> None:
        """Test get_key_by_kid returns correct key."""
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = jwks_response
            mock_client.get.return_value = mock_response
            mock_client.__aenter__.return_value = mock_client
            mock_client.__aexit__.return_value = AsyncMock()
            mock_client_class.return_value = mock_client

            key = await jwks_cache.get_key_by_kid("test-key-id-1")

            assert key is not None
            assert key["kid"] == "test-key-id-1"

    @pytest.mark.asyncio
    async def test_get_key_by_kid_returns_none_if_not_found(
        self, jwks_cache: JWKSCache, jwks_response: dict[str, Any]
    ) -> None:
        """Test get_key_by_kid returns None if key not found."""
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = jwks_response
            mock_client.get.return_value = mock_response
            mock_client.__aenter__.return_value = mock_client
            mock_client.__aexit__.return_value = AsyncMock()
            mock_client_class.return_value = mock_client

            # Try first call (will fail)
            # Then refresh (will also fail)
            key = await jwks_cache.get_key_by_kid("non-existent-key")

            assert key is None
            # Should try refreshing once
            assert mock_client.get.call_count == 2

    def test_clear_cache(self, jwks_cache: JWKSCache) -> None:
        """Test clear_cache clears the cache."""
        # Manually populate cache
        jwks_cache._cache["jwks"] = {"keys": []}

        assert jwks_cache.is_cached is True

        jwks_cache.clear_cache()

        assert jwks_cache.is_cached is False

    def test_is_cached_property(self, jwks_cache: JWKSCache) -> None:
        """Test is_cached property."""
        assert jwks_cache.is_cached is False

        # Populate cache
        jwks_cache._cache["jwks"] = {"keys": []}

        assert jwks_cache.is_cached is True

    def test_cache_age_property(self, jwks_cache: JWKSCache) -> None:
        """Test cache_age property."""
        from datetime import datetime

        assert jwks_cache.cache_age is None

        # Set last_fetch (use timezone-aware datetime to match implementation)
        jwks_cache._last_fetch = datetime.now(UTC)

        assert jwks_cache.cache_age is not None
        assert jwks_cache.cache_age.total_seconds() >= 0


@pytest.mark.unit
@pytest.mark.jwt
@pytest.mark.security
class TestJWKSFetchLimits:
    """Unverified tokens must not be able to drive outbound JWKS fetches."""

    @pytest.fixture
    def jwks_cache(self, mock_settings: Settings) -> JWKSCache:
        """Create JWKS cache instance."""
        return JWKSCache(mock_settings)

    @pytest.fixture
    def fetch(self, jwks_cache: JWKSCache, jwks_response: dict[str, Any]) -> Iterator[AsyncMock]:
        """Replace the outbound fetch."""
        with patch.object(jwks_cache, "_fetch_jwks", new_callable=AsyncMock) as mock_fetch:
            mock_fetch.return_value = jwks_response
            yield mock_fetch

    @pytest.fixture
    def clock(self) -> Iterator[MagicMock]:
        """Control the clock the fetch limits read."""
        with patch("app.auth.jwks_cache.time") as mock_time:
            mock_time.monotonic.return_value = 1000.0
            yield mock_time.monotonic

    @staticmethod
    def expire_ttl(jwks_cache: JWKSCache) -> None:
        """Drop what a TTL's worth of elapsed time would drop."""
        later = time.monotonic() + jwks_cache.cache_ttl + 1
        jwks_cache._cache.expire(later)
        jwks_cache._last_good.expire(later)

    async def test_unknown_kids_force_one_refresh_per_interval(
        self, jwks_cache: JWKSCache, fetch: AsyncMock, clock: MagicMock
    ) -> None:
        """Made-up kids share one forced refresh until the interval has passed."""
        for i in range(10):
            assert await jwks_cache.get_key_by_kid(f"made-up-{i}") is None
        assert fetch.await_count == 2  # first load, then one forced refresh

        clock.return_value += FORCED_REFRESH_MIN_INTERVAL_SECONDS
        for i in range(10):
            assert await jwks_cache.get_key_by_kid(f"made-up-{i}") is None
        assert fetch.await_count == 3

    async def test_concurrent_requests_all_see_a_rotated_key(
        self, jwks_cache: JWKSCache, fetch: AsyncMock, jwks_response: dict[str, Any]
    ) -> None:
        """Requests waiting on a forced refresh use its result instead of repeating it."""
        rotated = {"keys": [{**jwks_response["keys"][0], "kid": "rotated"}]}
        fetch.side_effect = [jwks_response, rotated]

        keys = await asyncio.gather(*(jwks_cache.get_key_by_kid("rotated") for _ in range(10)))

        assert keys == [rotated["keys"][0]] * 10
        assert fetch.await_count == 2

    async def test_failed_fetch_serves_last_good_keys(
        self,
        jwks_cache: JWKSCache,
        fetch: AsyncMock,
        clock: MagicMock,
        jwks_response: dict[str, Any],
    ) -> None:
        """Known keys survive an outage at TTL expiry, and retries are spaced out."""
        await jwks_cache.get_jwks()
        self.expire_ttl(jwks_cache)
        fetch.side_effect = JWKSError("Failed to fetch JWKS: HTTP 503")

        for _ in range(5):
            assert await jwks_cache.get_key_by_kid("test-key-id-1") == jwks_response["keys"][0]
            assert await jwks_cache.get_key_by_kid("made-up") is None
        assert fetch.await_count == 2

        clock.return_value += FAILED_FETCH_RETRY_SECONDS
        fetch.side_effect = None
        assert await jwks_cache.get_jwks() == jwks_response
        assert fetch.await_count == 3
        assert jwks_cache.is_cached is True

    async def test_last_good_keys_expire(self, jwks_cache: JWKSCache, fetch: AsyncMock) -> None:
        """An outage longer than the grace period fails closed."""
        await jwks_cache.get_jwks()
        self.expire_ttl(jwks_cache)
        jwks_cache._last_good.expire(
            time.monotonic() + jwks_cache.cache_ttl + STALE_JWKS_GRACE_SECONDS + 1
        )
        fetch.side_effect = JWKSError("Failed to fetch JWKS: HTTP 503")

        with pytest.raises(JWKSError):
            await jwks_cache.get_jwks()

    async def test_failed_first_fetch_is_not_retried_at_once(
        self, jwks_cache: JWKSCache, fetch: AsyncMock, clock: MagicMock
    ) -> None:
        """With no keys at all, requests fail without each one fetching."""
        fetch.side_effect = JWKSError("Failed to fetch JWKS: HTTP 503")
        for _ in range(5):
            with pytest.raises(JWKSError):
                await jwks_cache.get_key_by_kid("test-key-id-1")
        assert fetch.await_count == 1

        clock.return_value += FAILED_FETCH_RETRY_SECONDS
        fetch.side_effect = None
        assert await jwks_cache.get_key_by_kid("test-key-id-1") is not None

    async def test_clear_cache_drops_last_good_keys(
        self, jwks_cache: JWKSCache, fetch: AsyncMock
    ) -> None:
        """Cleared keys do not come back when the next fetch fails."""
        await jwks_cache.get_jwks()
        jwks_cache.clear_cache()
        fetch.side_effect = JWKSError("Failed to fetch JWKS: HTTP 503")

        with pytest.raises(JWKSError):
            await jwks_cache.get_jwks()
