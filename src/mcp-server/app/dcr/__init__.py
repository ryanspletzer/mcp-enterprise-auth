"""DCR (Dynamic Client Registration) emulation module."""

from app.dcr.client_detector import ClientDetector, ClientType
from app.dcr.client_registry import ClientRegistry
from app.dcr.endpoints import DCR_MAX_BODY_SIZE_BYTES
from app.dcr.endpoints import router as dcr_router
from app.dcr.rate_limit import DCRRateLimiter

__all__ = [
    "DCR_MAX_BODY_SIZE_BYTES",
    "ClientDetector",
    "ClientRegistry",
    "ClientType",
    "DCRRateLimiter",
    "dcr_router",
]
