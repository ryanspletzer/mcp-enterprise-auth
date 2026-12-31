"""Rate limiting for the DCR endpoints, which need no token."""

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import HTTPException, Request, Response, status
from fastapi.routing import APIRoute
from limits import RateLimitItemPerMinute
from limits.storage import MemoryStorage
from limits.strategies import FixedWindowRateLimiter

from app.utils.logging import get_logger

logger = get_logger(__name__)


class DCRRateLimiter:
    """Limits how many requests each client address can make in a minute.

    Counts are kept in memory, so each server process has its own.
    """

    def __init__(self, requests_per_minute: int) -> None:
        """Initialize the limiter.

        Args:
            requests_per_minute: Requests allowed per client address
        """
        self.limit = RateLimitItemPerMinute(requests_per_minute)
        self.strategy = FixedWindowRateLimiter(MemoryStorage())

    def check(self, request: Request) -> None:
        """Count a request, and refuse it if its client is over the limit.

        Args:
            request: FastAPI request

        Raises:
            HTTPException: If the client made too many requests
        """
        client_ip = request.client.host if request.client else "unknown"
        if self.strategy.hit(self.limit, client_ip):
            return

        logger.debug("dcr_rate_limited", client_ip=client_ip)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many registration requests",
            headers={"Retry-After": str(self.limit.get_expiry())},
        )


class RateLimitedRoute(APIRoute):
    """Route that checks the rate limit before the request body is read.

    A dependency or decorator would run only after FastAPI had read and validated
    the body, so requests with an invalid body would not be counted.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Wrap the default handler with the rate limit."""
        handler = super().get_route_handler()

        async def limit_then_handle(request: Request) -> Response:
            limiter: DCRRateLimiter = request.app.state.dcr_rate_limiter
            limiter.check(request)
            return await handler(request)

        return limit_then_handle
