"""JWKS (JSON Web Key Set) cache for JWT signature verification."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from cachetools import TTLCache

from app.config import Settings
from app.utils.exceptions import JWKSError
from app.utils.logging import get_logger

logger = get_logger(__name__)

# Minimum time between refreshes forced by a key ID missing from the cached set.
# The kid is read from an unverified token, so anyone can send unknown ones.
FORCED_REFRESH_MIN_INTERVAL_SECONDS = 30.0
# Minimum time between a failed fetch and the next attempt.
FAILED_FETCH_RETRY_SECONDS = 5.0
# How long past its TTL the last good key set is still served while fetches fail.
STALE_JWKS_GRACE_SECONDS = 3600


class JWKSCache:
    """Cache for JWKS (JSON Web Key Set) from Entra ID.

    Fetches and caches public keys used to verify JWT signatures.
    Implements automatic refresh and handles concurrent requests.
    Uses connection pooling for efficient HTTP client usage.
    """

    def __init__(self, settings: Settings) -> None:
        """Initialize JWKS cache.

        Args:
            settings: Application settings
        """
        self.settings = settings
        self.jwks_url = settings.ENTRA_JWKS_URL
        self.cache_ttl = settings.JWKS_CACHE_TTL_SECONDS

        # TTL cache for JWKS
        self._cache: TTLCache[str, dict[str, Any]] = TTLCache(maxsize=1, ttl=self.cache_ttl)
        # Last good key set, kept past the TTL to ride out failed fetches
        self._last_good: TTLCache[str, dict[str, Any]] = TTLCache(
            maxsize=1, ttl=self.cache_ttl + STALE_JWKS_GRACE_SECONDS
        )
        self._next_forced_refresh = 0.0
        self._next_fetch_retry = 0.0
        self._lock = asyncio.Lock()
        self._last_fetch: datetime | None = None

        # Reusable HTTP client with connection pooling
        self._http_client: httpx.AsyncClient | None = None

        logger.info(
            "jwks_cache_initialized",
            jwks_url=self.jwks_url,
            cache_ttl_seconds=self.cache_ttl,
        )

    def _get_http_client(self) -> httpx.AsyncClient:
        """Get or create HTTP client with connection pooling.

        Returns:
            Configured async HTTP client
        """
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(
                timeout=self.settings.JWKS_FETCH_TIMEOUT_SECONDS,
                limits=httpx.Limits(
                    max_keepalive_connections=self.settings.HTTP_MAX_KEEPALIVE_CONNECTIONS,
                    max_connections=self.settings.HTTP_MAX_CONNECTIONS,
                    keepalive_expiry=self.settings.HTTP_KEEPALIVE_EXPIRY_SECONDS,
                ),
            )
        return self._http_client

    async def close(self) -> None:
        """Close HTTP client and release resources."""
        if self._http_client is not None and not self._http_client.is_closed:
            await self._http_client.aclose()
            self._http_client = None
            logger.info("jwks_http_client_closed")

    async def get_jwks(self, force_refresh: bool = False) -> dict[str, Any]:
        """Get JWKS, fetching from Entra ID if not cached or expired.

        If a fetch fails, the last good key set is returned while it is within its
        grace period, and no new fetch is attempted for a short while.

        Args:
            force_refresh: Force refresh even if cached, at most once per
                FORCED_REFRESH_MIN_INTERVAL_SECONDS; sooner than that it is
                treated as an ordinary read

        Returns:
            JWKS dictionary

        Raises:
            JWKSError: If JWKS fetch fails and there is no last good key set
        """
        # Check cache first (unless force refresh)
        if not force_refresh and "jwks" in self._cache:
            logger.debug("jwks_cache_hit")
            return self._cache["jwks"]

        # Acquire lock to prevent concurrent fetches
        async with self._lock:
            now = time.monotonic()

            if force_refresh and now < self._next_forced_refresh:
                logger.debug("jwks_forced_refresh_throttled")
                force_refresh = False

            # Double-check cache after acquiring lock
            if not force_refresh and "jwks" in self._cache:
                logger.debug("jwks_cache_hit_after_lock")
                return self._cache["jwks"]

            # The last fetch has only just failed: answer without another attempt
            if now < self._next_fetch_retry:
                last_good = self._last_good.get("jwks")
                if last_good is None:
                    raise JWKSError(
                        "JWKS unavailable: the last fetch failed",
                        details={"jwks_url": self.jwks_url},
                    )
                return last_good

            # Fetch JWKS
            logger.info("jwks_fetching", url=self.jwks_url)
            try:
                jwks = await self._fetch_jwks()
            except JWKSError:
                self._next_fetch_retry = time.monotonic() + FAILED_FETCH_RETRY_SECONDS
                last_good = self._last_good.get("jwks")
                if last_good is None:
                    raise
                logger.warning("jwks_fetch_failed_serving_last_good")
                return last_good
            finally:
                if force_refresh:
                    self._next_forced_refresh = (
                        time.monotonic() + FORCED_REFRESH_MIN_INTERVAL_SECONDS
                    )

            # Cache JWKS
            self._cache["jwks"] = jwks
            self._last_good["jwks"] = jwks
            self._last_fetch = datetime.now(UTC)

            logger.info(
                "jwks_cached",
                num_keys=len(jwks.get("keys", [])),
                cache_ttl_seconds=self.cache_ttl,
            )

            return jwks

    async def _fetch_jwks(self) -> dict[str, Any]:
        """Fetch JWKS from Entra ID.

        Returns:
            JWKS dictionary

        Raises:
            JWKSError: If fetch fails
        """
        try:
            client = self._get_http_client()
            response = await client.get(self.jwks_url)
            response.raise_for_status()
            jwks: dict[str, Any] = response.json()

            # Validate JWKS structure
            if "keys" not in jwks or not isinstance(jwks["keys"], list):
                raise JWKSError(
                    "Invalid JWKS structure: missing or invalid 'keys' field",
                    details={"jwks_url": self.jwks_url},
                )

            if len(jwks["keys"]) == 0:
                raise JWKSError(
                    "JWKS contains no keys",
                    details={"jwks_url": self.jwks_url},
                )

            return jwks

        except httpx.HTTPStatusError as e:
            logger.error(
                "jwks_fetch_http_error",
                status_code=e.response.status_code,
                url=self.jwks_url,
                error=str(e),
            )
            raise JWKSError(
                f"Failed to fetch JWKS: HTTP {e.response.status_code}",
                details={
                    "jwks_url": self.jwks_url,
                    "status_code": e.response.status_code,
                },
            ) from e

        except httpx.RequestError as e:
            logger.error(
                "jwks_fetch_request_error",
                url=self.jwks_url,
                error=str(e),
            )
            raise JWKSError(
                f"Failed to fetch JWKS: {e!s}",
                details={"jwks_url": self.jwks_url},
            ) from e

        except Exception as e:
            logger.error(
                "jwks_fetch_unexpected_error",
                url=self.jwks_url,
                error=str(e),
            )
            raise JWKSError(
                f"Unexpected error fetching JWKS: {e!s}",
                details={"jwks_url": self.jwks_url},
            ) from e

    async def get_key_by_kid(self, kid: str) -> dict[str, Any] | None:
        """Get a specific key from JWKS by key ID (kid).

        Args:
            kid: Key ID from JWT header

        Returns:
            Key dictionary or None if not found

        Raises:
            JWKSError: If JWKS fetch fails
        """
        jwks = await self.get_jwks()
        keys: list[dict[str, Any]] = jwks.get("keys", [])

        for key in keys:
            if key.get("kid") == kid:
                logger.debug("jwks_key_found", kid=kid)
                return key

        # Key not found - try refreshing JWKS once
        logger.warning("jwks_key_not_found_refreshing", kid=kid)
        jwks = await self.get_jwks(force_refresh=True)
        refreshed_keys: list[dict[str, Any]] = jwks.get("keys", [])

        for key in refreshed_keys:
            if key.get("kid") == kid:
                logger.info("jwks_key_found_after_refresh", kid=kid)
                return key

        logger.error("jwks_key_not_found", kid=kid, num_keys=len(refreshed_keys))
        return None

    def clear_cache(self) -> None:
        """Clear the JWKS cache."""
        self._cache.clear()
        self._last_good.clear()
        logger.info("jwks_cache_cleared")

    @property
    def is_cached(self) -> bool:
        """Check if JWKS is currently cached."""
        return "jwks" in self._cache

    @property
    def cache_age(self) -> timedelta | None:
        """Get age of cached JWKS."""
        if self._last_fetch:
            return datetime.now(UTC) - self._last_fetch
        return None
